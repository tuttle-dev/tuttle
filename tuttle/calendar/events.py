"""Calendar entries as time tracking data: the columns they have and the tag in their title."""

import re

from pandera.pandas import (
    Bool,
    Column,
    # SchemaModel,
    DataFrameSchema,
    String,
    Timedelta,
)

time_tracking = DataFrameSchema(
    # TODO: fix datetime type
    # index=Index(DateTime, name="begin", allow_duplicates=True),
    columns={
        # "begin": Column(Timestamp, nullable=True),
        # "end": Column(DateTime, nullable=True),
        "title": Column(String, nullable=True),
        "tag": Column(String),
        "description": Column(String, nullable=True),
        "duration": Column(Timedelta),
        "all_day": Column(Bool, nullable=True),
    },
)


def extract_hashtag(string) -> str:
    """Extract the first hashtag from a string."""
    match = re.search(r"(#\S+)", string)
    if match:
        return match.group(1)
    else:
        return ""
