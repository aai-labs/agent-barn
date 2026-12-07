from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, model_validator


class SlackConversation(BaseModel):
    """The Slack conversation and person a turn answers, as the Agent's runtime names them."""

    model_config = ConfigDict(extra="forbid")
    channel_id: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9]+$")
    user_id: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9]+$")
    thread_ts: str | None = Field(default=None, max_length=32, pattern=r"^\d+\.\d+$")


class ChatGrantRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # The runtime session key of a Web Chat conversation, as the Communications adapter names it:
    # "[prefix]connection:{connection}:{location}:{thread}".
    session_key: str | None = Field(default=None, min_length=1, max_length=2048)
    # Or a Slack conversation of the Agent's own Slack app.
    slack: SlackConversation | None = None

    @model_validator(mode="after")
    def one_conversation(self) -> ChatGrantRequest:
        if (self.session_key is None) == (self.slack is None):
            raise ValueError("Name the conversation by session_key or by slack, not both")
        return self


class ChatGrantRead(BaseModel):
    grant: str
    expires_at: datetime
    # Who the grant acts for, so the Agent can say whose authority it used.
    member_name: str
    # The message the grant rests on (a Web Chat delivery id or a Slack message timestamp), so a
    # retried request made for that message can be recognised as the same request.
    message_id: str
