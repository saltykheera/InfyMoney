from __future__ import annotations

import json
from typing import Any

from loguru import logger
from pipecat.frames.frames import (
    BotStartedSpeakingFrame,
    BotStoppedSpeakingFrame,
    Frame,
    InputAudioRawFrame,
    InterimTranscriptionFrame,
    InterruptionFrame,
    OutputAudioRawFrame,
    TranscriptionFrame,
    UserStartedSpeakingFrame,
    UserStoppedSpeakingFrame,
)
from pipecat.serializers.base_serializer import FrameSerializer


class BrowserPCMSerializer(FrameSerializer):
    """Lightweight WebSocket serializer bridging browser Web Audio and Pipecat 1.19.

    - Incoming binary frames: raw 16-bit little-endian mono PCM at `input_sample_rate` (default 16000 Hz)
    - Outgoing binary frames: raw 16-bit little-endian mono PCM at `output_sample_rate` (default 24000 Hz)
    - Outgoing text frames: JSON UI events (`agent_state`, `transcript`, `interrupted`, etc.)
    - Incoming text frames: handled cleanly by the WebSocket control hook (ignored here if control JSON).
    """

    def __init__(self, input_sample_rate: int = 16000, output_sample_rate: int = 24000):
        super().__init__()
        self._input_sample_rate = input_sample_rate
        self._output_sample_rate = output_sample_rate

    async def serialize(self, frame: Frame) -> list[str | bytes]:
        if isinstance(frame, OutputAudioRawFrame):
            return [frame.audio]
        if isinstance(frame, BotStartedSpeakingFrame):
            return [json.dumps({"type": "agent_state", "state": "talking"})]
        if isinstance(frame, BotStoppedSpeakingFrame):
            return [json.dumps({"type": "agent_state", "state": "listening"})]
        if isinstance(frame, UserStartedSpeakingFrame):
            return [json.dumps({"type": "agent_state", "state": "listening"})]
        if isinstance(frame, UserStoppedSpeakingFrame):
            return [json.dumps({"type": "agent_state", "state": "thinking"})]
        if isinstance(frame, InterruptionFrame):
            return [json.dumps({"type": "interrupted"})]
        if isinstance(frame, TranscriptionFrame):
            return [
                json.dumps(
                    {
                        "type": "transcript",
                        "role": "user",
                        "text": frame.text,
                        "final": True,
                        "language": str(frame.language) if frame.language else None,
                    }
                )
            ]
        if isinstance(frame, InterimTranscriptionFrame):
            return [
                json.dumps(
                    {
                        "type": "transcript",
                        "role": "user",
                        "text": frame.text,
                        "final": False,
                        "language": str(frame.language) if frame.language else None,
                    }
                )
            ]
        return []

    async def deserialize(self, data: str | bytes) -> list[Frame]:
        if isinstance(data, (bytes, bytearray)):
            return [
                InputAudioRawFrame(
                    audio=bytes(data),
                    sample_rate=self._input_sample_rate,
                    num_channels=1,
                )
            ]
        if isinstance(data, str):
            try:
                msg: dict[str, Any] = json.loads(data)
                if msg.get("type") == "ping":
                    return []
            except Exception as exc:
                logger.debug("Ignoring non-JSON control text on voice WS: {}", exc)
        return []
