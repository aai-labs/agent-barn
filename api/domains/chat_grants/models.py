from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class ChatGrantRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # The runtime session key of the conversation the Agent is acting in, as the
    # Communications adapter names it: "[prefix]connection:{connection}:{location}:{thread}".
    session_key: str = Field(min_length=1, max_length=2048)


class ChatGrantRead(BaseModel):
    grant: str
    expires_at: datetime
    # Who the grant acts for, so the Agent can say whose authority it used.
    member_name: str
