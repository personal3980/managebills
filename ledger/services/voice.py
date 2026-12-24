"""Transcribe one short recording in memory. Transcription alone never changes the ledger."""

from django.conf import settings

from . import ai


class VoiceError(ValueError):
    pass


def transcribe(audio):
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
    result = ai.provider().audio.transcriptions.create(
        model=settings.OPENAI_TRANSCRIPTION_MODEL,
        file=(f"message.{fmt}", data, f"audio/{fmt}"),
    )
    text = result.text.strip()
    if not text:
        raise VoiceError("No speech detected. Please try again.")
    if len(text) > 600:
        raise VoiceError("Please record a shorter message, up to 600 characters.")
    return text
