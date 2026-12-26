import asyncio
from app.sarvam_rest import heuristic_extract_expenses
from app.serializer import BrowserPCMSerializer
from pipecat.frames.frames import (
    BotStartedSpeakingFrame,
    InputAudioRawFrame,
    OutputAudioRawFrame,
)


def test_hinglish_multi_expense_extraction():
    text = "Aaj metro mein 60, lunch mein 150 aur mummy ke liye 500 ki saree li"
    drafts = heuristic_extract_expenses(text)
    assert len(drafts) == 3
    assert sum(d.amount_paise for d in drafts) == 71000  # ₹710
    cats = [d.category for d in drafts]
    assert "Transport" in cats
    assert "Food" in cats
    assert "Shopping" in cats


def test_serializer_pcm_roundtrip():
    ser = BrowserPCMSerializer(input_sample_rate=16000, output_sample_rate=24000)
    raw = b"\x00\x01" * 160
    frames = asyncio.run(ser.deserialize(raw))
    assert len(frames) == 1
    assert isinstance(frames[0], InputAudioRawFrame)
    assert frames[0].sample_rate == 16000
    assert frames[0].audio == raw

    out = asyncio.run(ser.serialize(OutputAudioRawFrame(audio=raw, sample_rate=24000, num_channels=1)))
    assert out == [raw]

    events = asyncio.run(ser.serialize(BotStartedSpeakingFrame()))
    assert len(events) == 1
    assert '"talking"' in events[0]


if __name__ == "__main__":
    test_hinglish_multi_expense_extraction()
    test_serializer_pcm_roundtrip()
    print("voice-agent-server unit tests PASSED")
