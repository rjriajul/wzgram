from io import BytesIO

import pytest

from pyrogram import raw, types
from pyrogram.raw.core import TLObject

PEER = raw.types.InputPeerSelf()


def roundtrip(obj):
    return TLObject.read(BytesIO(obj.write()))


def test_empty_optional_vector_sets_flag_and_roundtrips():
    data = raw.types.InlineButtonTypeSwitchInline(query="", peer_types=[]).write()
    flags = int.from_bytes(data[4:8], "little")

    assert flags & (1 << 1)
    assert roundtrip(raw.types.InlineButtonTypeSwitchInline(query="", peer_types=[])).peer_types == []


def test_absent_optional_vector_reads_as_none():
    data = raw.types.InlineButtonTypeSwitchInline(query="").write()

    assert not int.from_bytes(data[4:8], "little") & (1 << 1)
    assert roundtrip(raw.types.InlineButtonTypeSwitchInline(query="")).peer_types is None


def test_non_empty_optional_vector_roundtrips():
    obj = raw.types.InlineButtonTypeSwitchInline(query="", peer_types=[raw.types.InlineQueryPeerTypePM()])

    assert roundtrip(obj).peer_types == [raw.types.InlineQueryPeerTypePM()]


def test_incomplete_shared_flag_group_raises_naming_fields():
    with pytest.raises(ValueError, match="Invoice requires all of: max_tip_amount, suggested_tip_amounts"):
        raw.types.Invoice(currency="USD", prices=[], max_tip_amount=5).write()

    with pytest.raises(ValueError, match="solution, solution_entities"):
        raw.types.InputMediaPoll(
            poll=raw.types.Poll(id=0, question=raw.types.TextWithEntities(text="q", entities=[]), answers=[], hash=0),
            solution_entities=[]
        ).write()


def test_complete_or_absent_shared_flag_group_writes():
    raw.types.Invoice(currency="USD", prices=[]).write()
    raw.types.Invoice(currency="USD", prices=[], max_tip_amount=5, suggested_tip_amounts=[]).write()
    raw.functions.stories.EditStory(peer=PEER, id=1, caption="x", entities=[]).write()


def test_switch_inline_button_without_peer_types_keeps_flag_absent():
    from pyrogram.types.bots_and_keyboards.inline_keyboard_button import write_button_type

    chosen = types.SwitchInlineQueryChosenChat(query="q")
    assert roundtrip(write_button_type(switch_inline_query_chosen_chat=chosen)).peer_types is None

    chosen = types.SwitchInlineQueryChosenChat(query="q", allow_user_chats=True)
    assert roundtrip(write_button_type(switch_inline_query_chosen_chat=chosen)).peer_types == [
        raw.types.InlineQueryPeerTypePM()
    ]


def test_user_parse_without_usernames():
    user = roundtrip(raw.types.User(id=1, first_name="a"))

    assert user.usernames is None
    assert user.restriction_reason is None
    assert types.User._parse(None, user).usernames is None
