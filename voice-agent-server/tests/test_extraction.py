import asyncio
from unittest.mock import AsyncMock

from app.pending import PendingActionState, is_explicit_confirmation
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


def test_single_confirmation_commits_on_first_yes():
    mock_client = AsyncMock()
    mock_client.resolve_account_id.return_value = "acc_1"
    mock_client.resolve_category_id.return_value = "cat_1"
    mock_client.create_transaction.return_value = {"id": "tx_1"}

    state = PendingActionState(mock_client)
    state.next_turn()
    state.stage(
        kind="transactions",
        summary="Chai ₹20 (Snacks)",
        payload={},
        drafts=[{"description": "Chai", "amount_paise": 2000, "category": "Snacks"}],
    )

    # Same-turn auto-confirm is blocked
    same_turn = asyncio.run(state.advance_confirmation(force_ui_approve=False))
    assert same_turn["status"] == "requires_confirmation"

    # Next turn user says yes -> commits immediately on single confirmation
    state.next_turn()
    committed = asyncio.run(state.advance_confirmation(force_ui_approve=False))
    assert committed["status"] == "committed"
    assert state.current is None
    assert is_explicit_confirmation("Save कर दो इसे, save कर दो।")
    assert is_explicit_confirmation("confirm")
    assert not is_explicit_confirmation("Create a budget of 20000")


if __name__ == "__main__":
    test_hinglish_multi_expense_extraction()
    test_serializer_pcm_roundtrip()
    test_single_confirmation_commits_on_first_yes()
    print("voice-agent-server unit tests PASSED")
