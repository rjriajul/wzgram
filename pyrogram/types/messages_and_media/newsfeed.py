#  Pyrogram - Telegram MTProto API Client Library for Python
#  Copyright (C) 2017-present Dan <https://github.com/delivrance>
#
#  This file is part of Pyrogram.
#
#  Pyrogram is free software: you can redistribute it and/or modify
#  it under the terms of the GNU Lesser General Public License as published
#  by the Free Software Foundation, either version 3 of the License, or
#  (at your option) any later version.
#
#  Pyrogram is distributed in the hope that it will be useful,
#  but WITHOUT ANY WARRANTY; without even the implied warranty of
#  MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
#  GNU Lesser General Public License for more details.
#
#  You should have received a copy of the GNU Lesser General Public License
#  along with Pyrogram.  If not, see <http://www.gnu.org/licenses/>.

from datetime import datetime
from typing import List, Optional, Union

import pyrogram
from pyrogram import raw, types, utils
from pyrogram.errors import ChannelInvalid

from ..object import Object


class NewsfeedPosition(Object):
    """Position of a channel post in the newsfeed.

    Parameters:
        date (:py:obj:`~datetime.datetime`):
            Date of the post.

        chat_id (``int`` | ``str``):
            Unique identifier (int) or username (str) of the channel.

        message_id (``int``):
            Identifier of the post in the channel.
    """

    def __init__(self, *, date: datetime, chat_id: Union[int, str], message_id: int):
        super().__init__()

        self.date = date
        self.chat_id = chat_id
        self.message_id = message_id

    async def write(self, client: "pyrogram.Client") -> "raw.types.FeedPosition":
        peer = await client.resolve_peer(self.chat_id)

        if not isinstance(peer, (raw.types.InputPeerChannel, raw.types.InputPeerChannelFromMessage)):
            raise ChannelInvalid

        return raw.types.FeedPosition(
            date=utils.datetime_to_timestamp(self.date),
            peer=raw.types.PeerChannel(channel_id=peer.channel_id),
            id=self.message_id
        )


class NewsfeedItemMessage(Object):
    """A recommended channel post.

    Parameters:
        message (:obj:`~pyrogram.types.Message`):
            The recommended post.

        recommendation_rank (``int``):
            One-based position of the post among the recommended posts.
    """

    def __init__(self, *, message: "types.Message", recommendation_rank: int):
        super().__init__()

        self.message = message
        self.recommendation_rank = recommendation_rank


class NewsfeedItemMessageAlbum(Object):
    """Several posts recommended together.

    Parameters:
        messages (List of :obj:`~pyrogram.types.Message`):
            Posts of the group.

        first_recommendation_rank (``int``):
            One-based position of the first post among the recommended posts.
    """

    def __init__(self, *, messages: List["types.Message"], first_recommendation_rank: int):
        super().__init__()

        self.messages = messages
        self.first_recommendation_rank = first_recommendation_rank


class NewsfeedItemInterestCategories(Object):
    """A prompt to choose interest categories, shown between recommended posts."""

    def __init__(self):
        super().__init__()


class NewsfeedRecommendations(Object):
    """Posts recommended in the newsfeed.

    Parameters:
        items (List of :obj:`~pyrogram.types.NewsfeedItemMessage` | :obj:`~pyrogram.types.NewsfeedItemMessageAlbum` | :obj:`~pyrogram.types.NewsfeedItemInterestCategories`):
            Recommended posts, groups of posts and interest prompts, in the order to show them.

        recommendation_id (``int``, *optional*):
            Identifier of this set of recommendations.
    """

    def __init__(
        self,
        *,
        items: List[Union["NewsfeedItemMessage", "NewsfeedItemMessageAlbum", "NewsfeedItemInterestCategories"]],
        recommendation_id: Optional[int] = None
    ):
        super().__init__()

        self.items = items
        self.recommendation_id = recommendation_id

    @staticmethod
    async def _parse(
        client: "pyrogram.Client",
        result: "raw.types.feed.ForYouFeed"
    ) -> "NewsfeedRecommendations":
        users = {i.id: i for i in result.users}
        chats = {i.id: i for i in result.chats}
        items = types.List()
        rank = 1

        for item in result.items:
            if isinstance(item, raw.types.FeedItemMessage):
                items.append(NewsfeedItemMessage(
                    message=await types.Message._parse(client, item.message, users, chats, replies=0),
                    recommendation_rank=rank
                ))
                rank += 1
            elif isinstance(item, raw.types.FeedItemMessageGroup):
                messages = types.List([
                    await types.Message._parse(client, post, users, chats, replies=0)
                    for post in item.messages
                ])
                items.append(NewsfeedItemMessageAlbum(messages=messages, first_recommendation_rank=rank))
                rank += len(messages)
            elif isinstance(item, raw.types.FeedItemInterestCategories):
                items.append(NewsfeedItemInterestCategories())

        return NewsfeedRecommendations(items=items, recommendation_id=result.recommendation_id)


class NewsfeedInterestCategory(Object):
    """An interest category used to recommend posts in the newsfeed.

    Parameters:
        id (``int``):
            Identifier of the category.

        title (``str``):
            Title of the category.

        emoji (``str``, *optional*):
            Emoji of the category.

        custom_emoji_id (``str``, *optional*):
            Identifier of the custom emoji of the category.
    """

    def __init__(
        self,
        *,
        id: int,
        title: str,
        emoji: Optional[str] = None,
        custom_emoji_id: Optional[str] = None
    ):
        super().__init__()

        self.id = id
        self.title = title
        self.emoji = emoji
        self.custom_emoji_id = custom_emoji_id


class NewsfeedInterestCategories(Object):
    """Interest categories of the newsfeed and the ones the current user chose.

    Parameters:
        categories (List of :obj:`~pyrogram.types.NewsfeedInterestCategory`):
            Available categories.

        selected_category_ids (List of ``int``):
            Identifiers of the chosen categories.
    """

    def __init__(
        self,
        *,
        categories: List["NewsfeedInterestCategory"],
        selected_category_ids: List[int]
    ):
        super().__init__()

        self.categories = categories
        self.selected_category_ids = selected_category_ids

    @staticmethod
    def _parse(result: "raw.base.feed.InterestCategories") -> "NewsfeedInterestCategories":
        return NewsfeedInterestCategories(
            categories=types.List(
                NewsfeedInterestCategory(
                    id=category.id,
                    title=category.title,
                    emoji=category.emoji,
                    custom_emoji_id=str(category.emoji_document_id) if category.emoji_document_id else None
                )
                for category in getattr(result, "categories", [])
            ),
            selected_category_ids=types.List(getattr(result, "selected", []))
        )
