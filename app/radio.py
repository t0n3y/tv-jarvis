"""Startet/stoppt Sunshine Live per mpv (nur Audio, kein Video-Fenster).

Der laufende Prozess wird ueber eine PID-Datei nachverfolgt, damit
leave_routine.py (ein eigener Prozessaufruf) ihn zuverlaessig wiederfindet und
beenden kann.
"""

from __future__ import annotations

import logging
import os
import signal
import subprocess
import time
from pathlib import Path

from app import radio_stations
from app.config import Config, ROOT_DIR

logger = logging.getLogger(__name__)

PID_FILE = ROOT_DIR / "data" / "radio.pid"

STOP_WAIT_TIMEOUT_SECONDS = 2.0


def _pid_alive(pid: int) -> bool:
    try:
        # Signal 0 = nur pruefen ob der Prozess existiert, nichts senden
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def is_playing() -> bool:
    if not PID_FILE.exists():
        return False
    pid = int(PID_FILE.read_text().strip() or 0)
    if pid <= 0:
        return False
    return _pid_alive(pid)


def start(cfg: Config) -> None:
    if not cfg.radio.enabled:
        return
    if is_playing():
        return

    station = radio_stations.current_station(cfg)
    stream_url = station["url"] if station else cfg.radio.stream_url
    if not stream_url:
        return

    PID_FILE.parent.mkdir(parents=True, exist_ok=True)
    args = ["mpv", "--no-video", "--really-quiet"]
    # Ueber PipeWire an den HDMI-Ausgang dieses Fernsehers: dann wirken die
    # Lauter/Leiser-Knoepfe der Fernbedienung auch aufs Radio. mpv spielt
    # dabei mit voller Lautstaerke, geregelt wird nur noch am Ausgang.
    from app import audio_control

    sink = audio_control.own_sink()
    if sink and sink[1]:
        args += ["--ao=pipewire", f"--audio-device=pipewire/{sink[1]}", "--volume=100"]
    else:
        # Kein PipeWire-Ausgang gefunden: wie frueher direkt per ALSA, mit
        # fester Lautstaerke aus config.yaml (radio.volume)
        args.append(f"--volume={cfg.radio.volume}")
        if cfg.audio.alsa_device:
            args.append(f"--audio-device=alsa/{cfg.audio.alsa_device}")
    args.append(stream_url)

    # Der Dienst laeuft ohne Desktop-Umgebung - PipeWire findet mpv nur
    # ueber XDG_RUNTIME_DIR des Benutzers
    env = os.environ.copy()
    env.setdefault("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")
    proc = subprocess.Popen(
        args,
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    PID_FILE.write_text(str(proc.pid))
    logger.info("Radio gestartet (PID %s)", proc.pid)


def stop() -> None:
    if not PID_FILE.exists():
        return
    pid = int(PID_FILE.read_text().strip() or 0)
    if pid > 0:
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            pass
        else:
            # Warten bis mpv wirklich beendet ist (und damit das ALSA-Geraet
            # freigegeben hat) - sonst kann eine direkt danach gestartete
            # TTS-Ausgabe mit "Geraet ist belegt" fehlschlagen.
            deadline = time.monotonic() + STOP_WAIT_TIMEOUT_SECONDS
            while _pid_alive(pid) and time.monotonic() < deadline:
                time.sleep(0.1)
            if _pid_alive(pid):
                logger.warning("Radio (PID %s) reagiert nicht auf SIGTERM, sende SIGKILL", pid)
                try:
                    os.kill(pid, signal.SIGKILL)
                except OSError:
                    pass
        logger.info("Radio gestoppt (PID %s)", pid)
    PID_FILE.unlink(missing_ok=True)
