"""The size of a text, counted by the database so that the text need not leave it."""

from __future__ import annotations

#: The characters outside a class of the token estimate (:mod:`cloud_agent_shared.text_tokens`),
#: a whole run in one match: what remains without them is the class's count. A match for each
#: character takes up to twenty times as long.
CJK_CLASS = r"[^぀-ヿ㐀-䶿一-鿿가-힯豈-﫿＀-￯]+"
ASCII_CLASS = r"[^\x01-\x7f]+"


def ascii_count_sql(text: str) -> str:
    """SQL counting ``text``'s ASCII characters. Every statement that sizes text uses these two."""
    return _count_sql(text, ASCII_CLASS, all_ascii=f"length({text})")


def cjk_count_sql(text: str) -> str:
    """SQL counting ``text``'s CJK characters. What is in neither class is the rest of its length."""
    return _count_sql(text, CJK_CLASS, all_ascii="0")


def _count_sql(text: str, outside: str, *, all_ascii: str) -> str:
    """Count what is left of ``text`` without the ``outside`` of a class.

    As many bytes as characters is all ASCII: that is ``all_ascii``, without a search.
    """
    return f"""CASE WHEN octet_length({text}) = length({text}) THEN {all_ascii}
                ELSE length(regexp_replace({text}, '{outside}', '', 'g')) END"""


def token_estimate_join_sql(text: str, name: str) -> str:
    """Join ``name.tokens``, the ``chars_cjk_v1`` estimate of ``text``, computed in Postgres.

    ``OFFSET 0`` keeps each count from being computed again wherever the estimate uses it.
    """
    return f"""CROSS JOIN LATERAL (
        SELECT CEIL(n.ascii / 4.0) + n.cjk + CEIL(GREATEST(n.chars - n.ascii - n.cjk, 0) / 2.0)
               AS tokens
        FROM (
            SELECT length(given.text) AS chars,
                   {cjk_count_sql("given.text")} AS cjk,
                   {ascii_count_sql("given.text")} AS ascii
            FROM (SELECT {text} AS text) given
            OFFSET 0
        ) n
    ) {name}"""
