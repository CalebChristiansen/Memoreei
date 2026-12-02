"""What the network tools return, as typed shapes: MCP clients get these as output schemas.

No ``from __future__ import annotations`` here: TypedDict reads NotRequired from the
annotations as written, and a string annotation hides it, making every key required.

Optional keys at the top level also allow null: the SDK fills an absent one with None
in the structured result, then checks that result against this schema.
"""
from typing import Any

from pydantic import Field
from typing_extensions import Annotated, NotRequired, TypedDict


class Message(TypedDict):
    id: Annotated[str, Field(description="Pass to get_context to read around this message")]
    date: Annotated[str, Field(description="When it was sent, YYYY-MM-DD HH:MM, owner's time zone")]
    platform: Annotated[str, Field(description="imessage, whatsapp, signal, …")]
    chat: Annotated[str, Field(description="The group's name, or the other person in a one-to-one chat")]
    group: Annotated[bool, Field(description="True for a group chat")]
    sender: Annotated[str, Field(description="Who wrote it; 'me' is the owner")]
    content: Annotated[str, Field(description="The message, as stored: usually 'sender: text'")]
    source: Annotated[str, Field(description="The chat's id, for the source filter")]
    deleted: NotRequired[Annotated[bool, Field(
        description="Deleted or unsent in its app after memoreei kept it; mark says when")]]
    mark: NotRequired[Annotated[str, Field(
        description="What its app did to it since, e.g. 'deleted in Signal on 2026-11-09' or "
                    "'expired in Signal'. memoreei kept it; say so if it matters")]]
    hit: NotRequired[Annotated[bool, Field(description="The message get_context was asked about")]]
    via: NotRequired[Annotated[str, Field(
        description="The other memoreei (a computer of the owner's) this copy came from")]]


class PersonMatch(TypedDict):
    name: str
    identifiers: Annotated[list[str], Field(description="Phone numbers and addresses known for them")]
    me: NotRequired[Annotated[bool, Field(description="This is the owner")]]


class SearchResult(TypedDict):
    results: Annotated[list[Message], Field(description="Best match first")]
    people: NotRequired[Annotated[list[PersonMatch] | None, Field(
        description="Who participant matched; more than one means the name was ambiguous")]]
    note: NotRequired[Annotated[str | None, Field(
        description="Why results are empty or broader than asked; read it before answering")]]
    weights_applied: NotRequired[Annotated[dict[str, float], Field(
        description="The weights this search ranked by: the defaults, with any given on top")]]


class Context(TypedDict):
    messages: Annotated[list[Message], Field(description="Oldest first")]


class PersonSources(TypedDict):
    name: str
    messages: int
    sources: Annotated[dict[str, int], Field(description="Each chat's source id and its message count")]


class GroupSource(TypedDict):
    name: str
    source: str
    messages: int


class Sources(TypedDict):
    total: Annotated[int, Field(description="Messages in the archive")]
    platforms: Annotated[list[str], Field(description="Values the source filter takes")]
    people: Annotated[list[PersonSources], Field(description="Most messages first")]
    groups: Annotated[list[GroupSource], Field(description="Most messages first")]
    memoreeis: NotRequired[Annotated[list[dict[str, Any]] | None, Field(
        description="Other memoreeis (the owner's computers) that send their messages here, and how many")]]
    not_shown: NotRequired[Annotated[dict[str, int] | None, Field(
        description="How many people, groups and unnamed chats were left out")]]
    note: NotRequired[Annotated[str | None, Field(description="How to see the rest")]]
