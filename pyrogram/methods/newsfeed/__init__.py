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

from .click_newsfeed_sponsored_message import ClickNewsfeedSponsoredMessage
from .get_newsfeed import GetNewsfeed
from .get_newsfeed_interest_categories import GetNewsfeedInterestCategories
from .get_newsfeed_sponsored_messages import GetNewsfeedSponsoredMessages
from .get_recommended_newsfeed import GetRecommendedNewsfeed
from .read_newsfeed import ReadNewsfeed
from .report_newsfeed_sponsored_message import ReportNewsfeedSponsoredMessage
from .search_recommended_newsfeed import SearchRecommendedNewsfeed
from .set_newsfeed_interest_categories import SetNewsfeedInterestCategories
from .set_newsfeed_message_interest import SetNewsfeedMessageInterest
from .view_newsfeed_sponsored_message import ViewNewsfeedSponsoredMessage


class Newsfeed(
    ClickNewsfeedSponsoredMessage,
    GetNewsfeed,
    GetNewsfeedInterestCategories,
    GetNewsfeedSponsoredMessages,
    GetRecommendedNewsfeed,
    ReadNewsfeed,
    ReportNewsfeedSponsoredMessage,
    SearchRecommendedNewsfeed,
    SetNewsfeedInterestCategories,
    SetNewsfeedMessageInterest,
    ViewNewsfeedSponsoredMessage
):
    pass
