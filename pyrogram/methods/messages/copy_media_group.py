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

import io
import os
from datetime import datetime
from typing import Any, Union, List, Optional

import pyrogram
from pyrogram import types, utils, raw
from pyrogram.file_id import FileType


class CopyMediaGroup:
    async def copy_media_group(
        self: "pyrogram.Client",
        chat_id: Union[int, str],
        from_chat_id: Union[int, str],
        message_id: int,
        captions: Optional[Union[List[str], str]] = None,
        disable_notification: Optional[bool] = None,
        reply_to_message_id: Optional[int] = None,
        schedule_date: Optional[datetime] = None,
        protect_content: Optional[bool] = None,
        effect_id: Optional[int] = None,
        show_caption_above_media: Optional[bool] = None,
        reply_parameters: Optional["types.ReplyParameters"] = None,
        message_thread_id: Optional[int] = None,
        direct_messages_topic_id: Optional[int] = None,
        allow_paid_broadcast: Optional[bool] = None,
        paid_message_star_count: Optional[int] = None,
        background: Optional[bool] = None,
        clear_draft: Optional[bool] = None,
        update_stickersets_order: Optional[bool] = None,
        send_as: Optional[Union[int, str]] = None,
        quick_reply_shortcut: Optional[int] = None,
        business_connection_id: Optional[str] = None,
        has_spoilers: Optional[bool] = None,
        video_covers: Optional[Union[Any, List[Any]]] = None,
        video_start_timestamps: Optional[Union[int, List[int]]] = None,
    ) -> List["types.Message"]:
        """Copy a media group by providing one of the message ids.

        .. include:: /_includes/usable-by/users-bots.rst

        Parameters:
            chat_id (``int`` | ``str``):
                Unique identifier (int) or username (str) of the target chat.
                For your personal cloud (Saved Messages) you can simply use "me" or "self".
                For a contact that exists in your Telegram address book you can use his phone number (str).

            from_chat_id (``int`` | ``str``):
                Unique identifier (int) or username (str) of the source chat where the original media group was sent.
                For your personal cloud (Saved Messages) you can simply use "me" or "self".
                For a contact that exists in your Telegram address book you can use his phone number (str).

            message_id (``int``):
                Message identifier in the chat specified in *from_chat_id*.

            captions (``str`` | List of ``str`` , *optional*):
                New caption for media, 0-1024 characters after entities parsing for each media.
                If not specified, the original caption is kept.
                Pass "" (empty string) to remove the caption.

                If a ``string`` is passed, it becomes a caption only for the first media.
                If a list of ``string`` passed, each element becomes caption for each media element.
                You can pass ``None`` in list to keep the original caption (see examples below).

            disable_notification (``bool``, *optional*):
                Sends the message silently.
                Users will receive a notification with no sound.

            reply_to_message_id (``int``, *optional*):
                If the message is a reply, ID of the original message.

            schedule_date (:py:obj:`~datetime.datetime`, *optional*):
                Date when the message will be automatically sent.

            protect_content (``bool``, *optional*):
                Protects the contents of the sent message from forwarding and saving.

            effect_id (``int`` ``64-bit``, *optional*):
                Unique identifier of the message effect to be added to the message; for private chats only.

            show_caption_above_media (``bool``, *optional*):
                Pass True, if the caption must be shown above the message media.

            reply_parameters (:obj:`~pyrogram.types.ReplyParameters`, *optional*):
                Describes reply parameters for the message that is being sent.

            message_thread_id (``int``, *optional*):
                Unique identifier of a message thread to which the message belongs.

            direct_messages_topic_id (``int``, *optional*):
                Unique identifier of the topic in a channel direct messages chat administered by the current user.

            allow_paid_broadcast (``bool``, *optional*):
                If True, you will be allowed to send up to 1000 messages per second.

            paid_message_star_count (``int``, *optional*):
                The number of Telegram Stars the user agreed to pay to send the messages.

            background (``bool``, *optional*):
                Pass True if the message is a background message.

            clear_draft (``bool``, *optional*):
                Pass True if the message draft should be cleared.

            update_stickersets_order (``bool``, *optional*):
                Pass True if the stickersets order should be updated.

            send_as (``int`` | ``str``, *optional*):
                Unique identifier (int) or username (str) of the chat to send the message as.

            quick_reply_shortcut (``int``, *optional*):
                Unique identifier of the quick reply shortcut.

            has_spoilers (``bool``, *optional*):
                Pass True to cover the copied media with a spoiler animation.

            video_covers (``str`` | ``BinaryIO`` | List of ``str`` | ``BinaryIO``, *optional*):
                New cover for videos of the group. Pass a single value to apply it to every video,
                or a list aligned with the media group (``None`` in the list keeps the original cover).
                Each value is a file path or a binary file-like object to upload, or a file_id.
                If not specified, the original cover of each video is kept.

            video_start_timestamps (``int`` | List of ``int``, *optional*):
                Start timestamp in seconds for videos of the group. Pass a single value to apply it to every video,
                or a list aligned with the media group (``None`` in the list keeps the original timestamp).
                If not specified, the original start timestamp of each video is kept.

            business_connection_id (``str``, *optional*):
                Unique identifier of the business connection.

        Returns:
            List of :obj:`~pyrogram.types.Message`: On success, a list of copied messages is returned.

        Example:
            .. code-block:: python

                # Copy a media group
                await app.copy_media_group(to_chat, from_chat, 123)

                await app.copy_media_group(to_chat, from_chat, 123, captions="single caption")
                
                await app.copy_media_group(to_chat, from_chat, 123,
                    captions=["caption 1", None, ""])
        """

        if reply_parameters is None and reply_to_message_id is not None:
            reply_parameters = types.ReplyParameters(
                message_id=reply_to_message_id
            )

        uploaded_covers = {}

        async def input_photo(source: Any) -> raw.base.InputPhoto:
            if isinstance(source, io.IOBase) or (
                isinstance(source, (str, os.PathLike)) and os.path.isfile(source)
            ):
                # One upload per distinct source, so a cover shared by several videos is sent once.
                key = source if isinstance(source, str) else id(source)

                if key not in uploaded_covers:
                    uploaded = await self.invoke(
                        raw.functions.messages.UploadMedia(
                            peer=await self.resolve_peer(chat_id),
                            media=raw.types.InputMediaUploadedPhoto(
                                file=await self.save_file(source)
                            )
                        )
                    )

                    uploaded_covers[key] = raw.types.InputPhoto(
                        id=uploaded.photo.id,
                        access_hash=uploaded.photo.access_hash,
                        file_reference=uploaded.photo.file_reference
                    )

                return uploaded_covers[key]

            return utils.get_input_media_from_file_id(source, FileType.PHOTO).id

        def pick(value: Any, index: int) -> Any:
            if isinstance(value, list):
                return value[index] if index < len(value) else None

            return value

        media_group = await self.get_media_group(from_chat_id, message_id)
        multi_media = []

        for i, message in enumerate(media_group):
            if message.photo:
                file_id = message.photo.file_id
            elif message.audio:
                file_id = message.audio.file_id
            elif message.document:
                file_id = message.document.file_id
            elif message.video:
                file_id = message.video.file_id
            else:
                raise ValueError("Message with this type can't be copied.")

            if message.video:
                cover = pick(video_covers, i)
                start_timestamp = pick(video_start_timestamps, i)

                if cover is not None:
                    video_cover = await input_photo(cover)
                elif message.video.video_cover:
                    video_cover = utils.get_input_media_from_file_id(
                        message.video.video_cover.file_id, FileType.PHOTO
                    ).id
                else:
                    video_cover = None

                media = utils.get_input_media_from_file_id(
                    file_id=file_id,
                    has_spoiler=has_spoilers if has_spoilers is not None else message.has_media_spoiler,
                    video_cover=video_cover,
                    video_start_timestamp=(
                        start_timestamp if start_timestamp is not None else message.video.video_start_timestamp
                    )
                )
            else:
                media = utils.get_input_media_from_file_id(
                    file_id=file_id,
                    has_spoiler=has_spoilers if has_spoilers is not None else message.has_media_spoiler
                )

            if isinstance(captions, list) and i < len(captions) and captions[i] is not None:
                text, entities = (await self.parser.parse(captions[i])).values()
            elif isinstance(captions, str):
                text, entities = (await self.parser.parse(captions if i == 0 else "")).values()
            elif message.caption and message.caption != "None":
                text, entities = (await utils.parse_text_entities(
                    self, message.caption, None, message.caption_entities
                )).values()
            else:
                text, entities = "", None

            multi_media.append(
                raw.types.InputSingleMedia(
                    media=media,
                    random_id=self.rnd_id(),
                    message=text,
                    entities=entities or None
                )
            )

        r = await self.invoke(
            raw.functions.messages.SendMultiMedia(
                peer=await self.resolve_peer(chat_id),
                multi_media=multi_media,
                silent=disable_notification if disable_notification is not None else None,
                reply_to=await utils.get_reply_to(
                    self,
                    reply_parameters,
                    message_thread_id,
                    direct_messages_topic_id=direct_messages_topic_id
                ),
                schedule_date=utils.datetime_to_timestamp(schedule_date),
                noforwards=protect_content,
                effect=effect_id,
                invert_media=show_caption_above_media if show_caption_above_media is not None else None,
                allow_paid_floodskip=allow_paid_broadcast if allow_paid_broadcast is not None else None,
                allow_paid_stars=paid_message_star_count if paid_message_star_count is not None else None,
                background=background if background is not None else None,
                clear_draft=clear_draft if clear_draft is not None else None,
                update_stickersets_order=update_stickersets_order if update_stickersets_order is not None else None,
                send_as=await self.resolve_peer(send_as) if send_as is not None else None,
                quick_reply_shortcut=raw.types.InputQuickReplyShortcutId(shortcut_id=quick_reply_shortcut) if quick_reply_shortcut is not None else None,
            ),
            sleep_threshold=60,
            business_connection_id=business_connection_id
        )

        if business_connection_id:
            return await utils.parse_messages(self, r)

        return await utils.parse_messages(
            self,
            raw.types.messages.Messages(
                messages=[m.message for m in filter(
                    lambda u: isinstance(u, (raw.types.UpdateNewMessage,
                                             raw.types.UpdateNewChannelMessage,
                                             raw.types.UpdateNewScheduledMessage)),
                    r.updates
                )],
                topics=[],
                users=r.users,
                chats=r.chats
            )
        )
