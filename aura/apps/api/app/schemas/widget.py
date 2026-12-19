"""Widget registration and public configuration schemas.

The split that matters
----------------------
Request X §3 asks which options a customer may set and which the platform
enforces. The answer is structural rather than documentary: **the enforced half
has no fields here.** There is no `show_citations`, no `require_disclaimer`, no
`grounding_mode`. A customer cannot turn off citations because there is nothing
to send that would turn them off, and a future reviewer cannot be talked into
adding one without adding it to this file, in public, under this docstring.

What a customer controls is presentation: colours, copy, placement, language.
What the platform controls is everything that makes an answer trustworthy:
grounding, abstention, conflict disclosure, citations, scope refusals, the
credential screen, and the disclaimer.

Why strings are validated this hard
-----------------------------------
Every value here is rendered inside the widget on someone else's page. The
widget renders through `textContent` and never `innerHTML`, so this layer is
the second line rather than the only one — but a colour string is interpolated
into a CSS custom property, and CSS is a place where `;` and `}` and `url(`
have meaning. The validators below are allowlists for that reason: a hex colour
is seven characters from a sixteen-character alphabet and nothing else.
"""

from __future__ import annotations

import re
import uuid
from datetime import datetime
from typing import Annotated, Literal

from pydantic import Field, field_validator

from app.schemas.common import AuraModel
from app.services.answers.language import Language
from app.services.widget.origins import normalise_origin

MAX_ORIGINS = 20
MAX_SUGGESTED_QUESTIONS = 6
MAX_TEXT = 200
MAX_DISCLAIMER = 500

#: Exactly `#rrggbb`. Not `rgb()`, not a named colour, not `var(--x)`.
#: Three-digit shorthand is excluded so there is one representation to reason
#: about rather than two.
_HEX_COLOUR = re.compile(r"^#[0-9a-fA-F]{6}$")

#: Control characters have no business in a label and are the usual payload for
#: terminal- and log-injection tricks. Newlines included: every field here is
#: single-line copy.
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


def _clean_text(value: str, field: str) -> str:
    text = value.strip()
    if _CONTROL.search(text):
        raise ValueError(f"{field} must not contain control characters")
    return text


class WidgetAppearance(AuraModel):
    """Customer-configurable presentation. Every field is optional."""

    theme: Literal["light", "dark", "auto"] = "auto"
    #: Drives the accent of the launcher, the send button and focus rings.
    accent_colour: Annotated[str | None, Field(max_length=7)] = None
    position: Literal["bottom-right", "bottom-left"] = "bottom-right"

    assistant_name: Annotated[str | None, Field(max_length=MAX_TEXT)] = None
    welcome_message: Annotated[str | None, Field(max_length=MAX_TEXT)] = None
    launcher_label: Annotated[str | None, Field(max_length=60)] = None
    #: Only a URL to an image. Never markup; see `_check_url`.
    logo_url: Annotated[str | None, Field(max_length=500)] = None
    launcher_icon_url: Annotated[str | None, Field(max_length=500)] = None

    show_header: bool = True
    #: Appended to, never a replacement for, the platform disclaimer. The
    #: platform line is emitted by the widget itself and is not configurable.
    footer_note: Annotated[str | None, Field(max_length=MAX_DISCLAIMER)] = None

    start_open: bool = False

    default_language: Language = Language.ENGLISH
    available_languages: list[Language] = Field(
        default_factory=lambda: [Language.ENGLISH, Language.HINDI, Language.HINGLISH]
    )
    suggested_questions: list[Annotated[str, Field(max_length=MAX_TEXT)]] = Field(
        default_factory=list
    )

    @field_validator("accent_colour")
    @classmethod
    def _check_colour(cls, value: str | None) -> str | None:
        if value is None:
            return None
        candidate = value.strip()
        if not _HEX_COLOUR.match(candidate):
            raise ValueError(
                "accent_colour must be a 6-digit hex colour such as '#7c3aed'. "
                "Functional notations, named colours and var() are rejected "
                "because this value is interpolated into a stylesheet."
            )
        return candidate.lower()

    @field_validator("logo_url", "launcher_icon_url")
    @classmethod
    def _check_url(cls, value: str | None) -> str | None:
        """HTTPS only, and no scheme that can execute.

        `javascript:` is the obvious one. `data:` is excluded as well: an
        SVG data URL is a script execution vector in some rendering contexts,
        and allowing it would mean this field could carry markup after all.
        """
        if value is None:
            return None
        candidate = value.strip()
        if not candidate:
            return None
        if not candidate.lower().startswith("https://"):
            raise ValueError(
                "Image URLs must be absolute https:// URLs. "
                "data:, javascript: and http: are rejected."
            )
        if _CONTROL.search(candidate):
            raise ValueError("Image URLs must not contain control characters")
        return candidate

    @field_validator("assistant_name", "welcome_message", "launcher_label", "footer_note")
    @classmethod
    def _check_text(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = _clean_text(value, "text")
        return cleaned or None

    @field_validator("suggested_questions")
    @classmethod
    def _check_questions(cls, value: list[str]) -> list[str]:
        if len(value) > MAX_SUGGESTED_QUESTIONS:
            raise ValueError(f"At most {MAX_SUGGESTED_QUESTIONS} suggested questions")
        return [cleaned for item in value if (cleaned := _clean_text(item, "suggested question"))]

    @field_validator("available_languages")
    @classmethod
    def _check_languages(cls, value: list[Language]) -> list[Language]:
        if not value:
            raise ValueError("At least one available language is required")
        # Deduplicate while preserving the operator's ordering, which is the
        # order the language picker renders in.
        seen: list[Language] = []
        for language in value:
            if language not in seen:
                seen.append(language)
        return seen


class WidgetCreate(AuraModel):
    name: Annotated[str, Field(min_length=1, max_length=120)]
    allowed_origins: list[Annotated[str, Field(max_length=253)]]
    appearance: WidgetAppearance = Field(default_factory=WidgetAppearance)

    @field_validator("allowed_origins")
    @classmethod
    def _check_origins(cls, value: list[str]) -> list[str]:
        """Normalise and reject anything that is not a usable web origin.

        Rejecting at registration rather than at match time means an operator
        finds out about a typo when they create the widget, not when a customer
        reports that the chat will not open.
        """
        if not value:
            raise ValueError(
                "At least one allowed origin is required. A widget with no "
                "origins can never open a session, which is a silent failure "
                "rather than a safe default."
            )
        if len(value) > MAX_ORIGINS:
            raise ValueError(f"At most {MAX_ORIGINS} allowed origins")

        normalised: list[str] = []
        for entry in value:
            origin = normalise_origin(entry)
            if origin is None:
                raise ValueError(
                    f"{entry!r} is not a valid origin. Use scheme://host[:port], "
                    "for example https://www.example.com."
                )
            if origin not in normalised:
                normalised.append(origin)
        return normalised


class WidgetUpdate(AuraModel):
    name: Annotated[str | None, Field(min_length=1, max_length=120)] = None
    allowed_origins: list[Annotated[str, Field(max_length=253)]] | None = None
    appearance: WidgetAppearance | None = None
    revoked: bool | None = None

    _check_origins = field_validator("allowed_origins")(
        WidgetCreate._check_origins.__func__  # type: ignore[attr-defined]
    )


class WidgetRead(AuraModel):
    """The operator's view. Includes the owning tenant's own widget metadata."""

    id: uuid.UUID
    public_id: str
    name: str
    allowed_origins: list[str]
    appearance: WidgetAppearance
    revoked_at: datetime | None
    created_at: datetime
    updated_at: datetime


class WidgetPage(AuraModel):
    items: list[WidgetRead]
    total: int
    limit: int
    offset: int


class WidgetPublicConfig(AuraModel):
    """What an anonymous browser on a customer page is allowed to learn.

    Deliberately not a `WidgetRead`. It carries no tenant id, no owner, no
    internal uuid, no origin list and no timestamps — nothing that would let
    someone holding a widget id learn about the organisation behind it, or
    enumerate ids and correlate two of them to the same tenant (§5.9).

    The `name` field is the *assistant's display name*, not the operator's
    label for the widget, which is internal.
    """

    widget_id: str
    appearance: WidgetAppearance
    #: Platform-enforced, sent so the widget can render them without having to
    #: hard-code policy that the server owns. The widget cannot switch them
    #: off; it receives them already decided.
    disclaimer: str
    #: The ceiling on one anonymous conversation, so the UI can say what is
    #: happening instead of failing at message 51.
    max_messages: int


class WidgetSessionRead(AuraModel):
    token: str
    #: Seconds. The widget renews at roughly half this, so a long-lived page
    #: never shows an expiry error.
    expires_in: int
    config: WidgetPublicConfig
