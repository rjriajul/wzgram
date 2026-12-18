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

from typing import Dict, List, Optional, Union

import pyrogram
from pyrogram import enums, raw, types

from ..object import Object


class NewsfeedSponsoredMessage(Object):
    """A sponsored message shown in the newsfeed.

    Parameters:
        id (``bytes``):
            Unique identifier of the sponsored message, used to view, click or report it.

        title (``str``):
            Title of the sponsored message.

        text (``str``):
            Text of the sponsored message.

        url (``str``):
            URL to open when the sponsored message is clicked.

        button_text (``str``):
            Text of the button of the sponsored message.

        is_recommended (``bool``):
            True, if the message must be labeled as recommended instead of sponsored.

        can_be_reported (``bool``):
            True, if the message can be reported.

        entities (List of :obj:`~pyrogram.types.MessageEntity`, *optional*):
            Special entities that appear in the text.

        photo (:obj:`~pyrogram.types.Photo`, *optional*):
            Photo of the sponsor.

        media (:obj:`~pyrogram.types.Photo` | :obj:`~pyrogram.types.Animation` | :obj:`~pyrogram.types.Video`, *optional*):
            Photo, animation or video attached to the message.

        accent_color_id (``int``, *optional*):
            Identifier of the accent color of the message.

        background_custom_emoji_id (``str``, *optional*):
            Identifier of the custom emoji shown on the background of the message.

        sponsor_info (``str``, *optional*):
            Information about the sponsor.

        additional_info (``str``, *optional*):
            Additional information about the message.

        min_display_duration (``int``, *optional*):
            Minimum time in seconds the message must be shown.

        max_display_duration (``int``, *optional*):
            Maximum time in seconds the message must be shown.
    """

    def __init__(
        self,
        *,
        id: bytes,
        title: str,
        text: str,
        url: str,
        button_text: str,
        is_recommended: bool,
        can_be_reported: bool,
        entities: Optional[List["types.MessageEntity"]] = None,
        photo: Optional["types.Photo"] = None,
        media: Optional[Union["types.Photo", "types.Animation", "types.Video"]] = None,
        accent_color_id: Optional[int] = None,
        background_custom_emoji_id: Optional[str] = None,
        sponsor_info: Optional[str] = None,
        additional_info: Optional[str] = None,
        min_display_duration: Optional[int] = None,
        max_display_duration: Optional[int] = None
    ):
        super().__init__()

        self.id = id
        self.title = title
        self.text = text
        self.url = url
        self.button_text = button_text
        self.is_recommended = is_recommended
        self.can_be_reported = can_be_reported
        self.entities = entities
        self.photo = photo
        self.media = media
        self.accent_color_id = accent_color_id
        self.background_custom_emoji_id = background_custom_emoji_id
        self.sponsor_info = sponsor_info
        self.additional_info = additional_info
        self.min_display_duration = min_display_duration
        self.max_display_duration = max_display_duration

    @staticmethod
    def _parse(
        client: "pyrogram.Client",
        message: "raw.types.SponsoredMessage",
        users: Dict[int, "raw.base.User"]
    ) -> "NewsfeedSponsoredMessage":
        entities = types.List(filter(None, (
            types.MessageEntity._parse(client, entity, users)
            for entity in message.entities or []
        )))
        color = message.color
        background_emoji_id = getattr(color, "background_emoji_id", None)

        return NewsfeedSponsoredMessage(
            id=message.random_id,
            title=message.title,
            text=message.message,
            url=message.url,
            button_text=message.button_text,
            is_recommended=bool(message.recommended),
            can_be_reported=bool(message.can_report),
            entities=entities or None,
            photo=types.Photo._parse(client, message.photo),
            media=NewsfeedSponsoredMessage._parse_media(client, message.media),
            accent_color_id=getattr(color, "accent_color", getattr(color, "color", None)),
            background_custom_emoji_id=str(background_emoji_id) if background_emoji_id else None,
            sponsor_info=message.sponsor_info,
            additional_info=message.additional_info,
            min_display_duration=message.min_display_duration,
            max_display_duration=message.max_display_duration
        )

    @staticmethod
    def _parse_media(
        client: "pyrogram.Client",
        media: Optional["raw.base.MessageMedia"]
    ) -> Optional[Union["types.Photo", "types.Animation", "types.Video"]]:
        if isinstance(media, raw.types.MessageMediaPhoto):
            return types.Photo._parse(client, media.photo, media.ttl_seconds)

        if isinstance(media, raw.types.MessageMediaDocument) and isinstance(media.document, raw.types.Document):
            document = media.document
            attributes = {type(attribute): attribute for attribute in document.attributes}
            file_name = getattr(attributes.get(raw.types.DocumentAttributeFilename), "file_name", None)
            video = attributes.get(raw.types.DocumentAttributeVideo)

            if raw.types.DocumentAttributeAnimated in attributes:
                return types.Animation._parse(client, document, video, file_name)

            if video:
                return types.Video._parse(
                    client, document, video, file_name, media.ttl_seconds,
                    media.video_cover, media.video_timestamp, media.alt_documents or []
                )

        return None


class NewsfeedSponsoredMessages(Object):
    """Sponsored messages of the newsfeed and where to show them.

    Parameters:
        messages (List of :obj:`~pyrogram.types.NewsfeedSponsoredMessage`):
            Sponsored messages to show.

        messages_before_first (``int``):
            Number of posts to show before the first sponsored message.

        messages_between (``int``):
            Number of posts to show between two sponsored messages.
    """

    def __init__(
        self,
        *,
        messages: List["NewsfeedSponsoredMessage"],
        messages_before_first: int,
        messages_between: int
    ):
        super().__init__()

        self.messages = messages
        self.messages_before_first = messages_before_first
        self.messages_between = messages_between

    @staticmethod
    def _parse(
        client: "pyrogram.Client",
        result: "raw.base.messages.SponsoredMessages"
    ) -> "NewsfeedSponsoredMessages":
        users = {i.id: i for i in getattr(result, "users", [])}
        between = getattr(result, "posts_between", None) or 0
        before_first = getattr(result, "first_after_posts", None)

        return NewsfeedSponsoredMessages(
            messages=types.List(
                NewsfeedSponsoredMessage._parse(client, message, users)
                for message in getattr(result, "messages", [])
            ),
            messages_before_first=between if before_first is None else before_first,
            messages_between=between
        )


class SponsoredMessageReportOption(Object):
    """An option the user can choose when reporting a sponsored message.

    Parameters:
        id (``bytes``):
            Identifier of the option, to pass back when reporting again.

        text (``str``):
            Text of the option.
    """

    def __init__(self, *, id: bytes, text: str):
        super().__init__()

        self.id = id
        self.text = text


class SponsoredMessageReportResult(Object):
    """Result of reporting a sponsored message.

    Parameters:
        status (:obj:`~pyrogram.enums.SponsoredMessageReportStatus`):
            Status of the report.

        title (``str``, *optional*):
            Title to show above the options.

        options (List of :obj:`~pyrogram.types.SponsoredMessageReportOption`, *optional*):
            Options to choose from when the report needs more details.
    """

    def __init__(
        self,
        *,
        status: "enums.SponsoredMessageReportStatus",
        title: Optional[str] = None,
        options: Optional[List["SponsoredMessageReportOption"]] = None
    ):
        super().__init__()

        self.status = status
        self.title = title
        self.options = options

    @staticmethod
    def _parse(
        result: "raw.base.channels.SponsoredMessageReportResult"
    ) -> "SponsoredMessageReportResult":
        if isinstance(result, raw.types.channels.SponsoredMessageReportResultChooseOption):
            return SponsoredMessageReportResult(
                status=enums.SponsoredMessageReportStatus.OPTION_REQUIRED,
                title=result.title,
                options=types.List(
                    SponsoredMessageReportOption(id=option.option, text=option.text)
                    for option in result.options
                )
            )

        if isinstance(result, raw.types.channels.SponsoredMessageReportResultAdsHidden):
            return SponsoredMessageReportResult(status=enums.SponsoredMessageReportStatus.ADS_HIDDEN)

        return SponsoredMessageReportResult(status=enums.SponsoredMessageReportStatus.REPORTED)
