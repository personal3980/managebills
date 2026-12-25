"""Transcribe one short recording in memory. Transcription alone never changes the ledger."""

from django.conf import settings

from . import ai, demo_budget


class VoiceError(ValueError):
    pass


def transcribe(audio, *, client):
    if not audio or not 0 < audio.size <= settings.MAX_FILE:
        raise VoiceError("Record one short message up to 5 MB.")
    data = audio.read()
    if data.startswith(b"\x1aE\xdf\xa3"):
        fmt = "webm"
    elif data[4:8] == b"ftyp":
        fmt = "mp4"
    elif data.startswith(b"OggS"):
        fmt = "ogg"
    elif data.startswith(b"RIFF") and data[8:12] == b"WAVE":
        fmt = "wav"
    else:
        raise VoiceError("Record in WebM, MP4, Ogg or WAV format.")
    model = settings.OPENAI_TRANSCRIPTION_MODEL

    def send():
        return ai.provider(client).audio.transcriptions.create(
            model=model,
            file=(f"message.{fmt}", data, f"audio/{fmt}"),
        )

    if client.demo_until:
        demo_budget.require(client, model, "gpt-4o-mini-transcribe")
        # One unchunked transcription. Reserve the full model context and output cap.
        ceiling = 16_000 * 3_000 + 2_000 * 5_000
        result = demo_budget.request(client, ceiling, send, demo_budget.voice_cost)
    else:
        result = send()
    text = result.text.strip()
    if not text:
        raise VoiceError("No speech detected. Please try again.")
    if len(text) > 600:
        raise VoiceError("Please record a shorter message, up to 600 characters.")
    return text
