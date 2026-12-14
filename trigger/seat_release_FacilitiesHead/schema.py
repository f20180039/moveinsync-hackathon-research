"""The shape of a next-week seat-release plan. One Pydantic model, shared by
the LangChain parser, the deterministic fallback and the Slack formatter -- so
a plan written by the model and one written without a model render identically.

Note what is NOT in here: no seat counts, no vehicle counts, no percentages.
Every figure is computed in stats.py and rendered by format.py straight from
that dict. The model is given the finished table and asked for prose ABOUT it;
if it were allowed to carry the numbers, a hallucinated release count would
reach a Facilities Head as an instruction to give cabs back.

Note what is ALSO not in here: any field that could name a person. A seat is
released from a roster, not from a rider, and the schema does not offer the
model a slot to put a name in.
"""
from __future__ import annotations

from pydantic import BaseModel, Field


class SliceCall(BaseModel):
    day: str = Field(description="YYYY-MM-DD")
    slice: str = Field(description="A site or shift band -- never a person")
    action: str = Field(description="RELEASE or HOLD")
    why: str = Field(default="", description="One short operational reason")


class SeatReleasePlan(BaseModel):
    headline: str = Field(description="One line the Facilities Head reads first")
    outlook: str = Field(description="Next week's no-show shape, one or two sentences")
    release_where: list[str] = Field(default_factory=list,
                                     description="Where to release seats, and why")
    confirm_where: list[str] = Field(
        default_factory=list,
        description="Where to confirm riders before releasing anything")
    slice_calls: list[SliceCall] = Field(default_factory=list)
    evidence_caveats: list[str] = Field(
        default_factory=list,
        description="Thin basis days, screened anomalies, withheld days")
    recommended_actions: list[str] = Field(default_factory=list,
                                           description="What to do before Monday")
    reasoning: str = Field(default="", description="Brief reasoning behind the plan")
