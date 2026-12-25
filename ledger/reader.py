"""Run document and audio decoders in a disposable process with no application credentials."""

import io
import json
import os
import socket
import struct
import subprocess
import sys
from dataclasses import asdict
from pathlib import Path
from threading import BoundedSemaphore

slots = BoundedSemaphore(2)


class InvalidFile(ValueError):
    pass


def scan(data):
    from django.conf import settings

    if not settings.SCANNER_HOST:
        return
    try:
        with socket.create_connection((settings.SCANNER_HOST, 3310), timeout=15) as sock:
            sock.sendall(b"zINSTREAM\0")
            for start in range(0, len(data), 65536):
                block = data[start : start + 65536]
                sock.sendall(struct.pack(">I", len(block)) + block)
            sock.sendall(bytes(4))
            if sock.recv(4096).strip(b"\0\r\n") != b"stream: OK":
                raise InvalidFile("File rejected by malware scanner.")
    except OSError as exc:
        raise InvalidFile("File scan unavailable. Please try again shortly.") from exc


def read(data, suffix, *, audio=False):
    from django.conf import settings

    scan(data)
    env = {
        "PYTHON_DOTENV_DISABLED": "1",
        "DJANGO_SETTINGS_MODULE": "config.settings",
        "DJANGO_SECRET_KEY": "offline-reader",
        "OPENBLAS_NUM_THREADS": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    if settings.OPENAI_CHAT_API_KEY:
        env["OPENAI_CHAT_API_KEY"] = "format-detection-only"
    if sys.platform == "win32":
        env["SystemRoot"] = os.environ["SystemRoot"]
    if not slots.acquire(timeout=3):
        raise InvalidFile("Document readers are busy. Try again shortly.")
    try:
        result = subprocess.run(
            [sys.executable, "-m", "ledger.reader", "voice" if audio else "document", suffix],
            env=env,
            cwd=Path(__file__).resolve().parents[1],
            input=data,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=25,
            check=True,
        )
        parsed = json.loads(result.stdout)
    except (ValueError, subprocess.SubprocessError) as exc:
        raise InvalidFile("Cannot read this file within safe processing limits.") from exc
    finally:
        slots.release()
    if "error" in parsed:
        raise InvalidFile(parsed["error"])
    return parsed["chunks"]


def check_audio(data):
    import av

    # Decode actual samples. Browser WebM recordings often omit duration metadata.
    seconds = 0
    with av.open(
        io.BytesIO(data),
        options={
            "protocol_whitelist": "pipe",
            "format_whitelist": "matroska,webm,ogg,wav,mov,mp4,m4a,3gp,3g2,mj2",
        },
    ) as stream:
        if len(stream.streams.audio) != 1 or stream.streams.video:
            raise InvalidFile("Choose an audio-only recording.")
        for frame in stream.decode(audio=0):
            seconds += frame.samples / frame.sample_rate
            if seconds > 46:  # allow a final recorder chunk after the 45 second timer
                raise InvalidFile("Record no more than 45 seconds.")
    if not seconds:
        raise InvalidFile("No audio detected.")


def main():
    if sys.platform == "linux":
        import resource

        resource.setrlimit(resource.RLIMIT_CPU, (18, 20))
        resource.setrlimit(resource.RLIMIT_AS, (1024**3, 1024**3))
    data = sys.stdin.buffer.read(5 * 1024**2 + 1)
    if len(data) > 5 * 1024**2:
        raise InvalidFile("Maximum file size is 5 MB.")
    chunks = []
    if sys.argv[1] == "voice":
        check_audio(data)
    else:
        import django

        django.setup()
        from ledger.services.imports import ImportIssue, read_chunks

        size = 0
        try:
            for chunk in read_chunks("upload" + sys.argv[2], data):
                row = asdict(chunk)
                size += len(json.dumps(row, default=str).encode())
                if size > 24 * 1024**2 or len(chunks) >= 100:
                    raise InvalidFile("Split this document into smaller files.")
                chunks.append(row)
        except ImportIssue as error:
            raise InvalidFile(str(error)) from error
    print(json.dumps({"chunks": chunks}, default=str))


if __name__ == "__main__":
    try:
        main()
    except InvalidFile as exc:
        print(json.dumps({"error": str(exc)}))
