"""Whole numbers from query parameters, kept to what the database can hold.

Apps send counts, offsets, sizes and positions as text. A number past the range
of a Postgres integer (say offset=99999999999999999999) made the query fail and the
answer a 500; here it becomes the nearest end of the range instead, which reads as
"all of them" or "past the end".
"""

INT_MAX = 2**31 - 1


def to_int(value, default: int = 0) -> int:
    """value as an int between -INT_MAX and INT_MAX; default when missing or not a whole number."""
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    return max(-INT_MAX, min(number, INT_MAX))
