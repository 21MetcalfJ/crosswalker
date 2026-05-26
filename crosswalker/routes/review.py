"""Review route — POST /api/crosswalk/update."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

router = APIRouter()


class UpdateRow(BaseModel):
    precinct_report: str
    pct_matched: str | None = None
    manual_match: str | None = None
    verified: str | None = None
    skip: bool = False
    absentee: bool = False
    notes: str | None = None


class UpdateRequest(BaseModel):
    rows: list[UpdateRow]


@router.post("/crosswalk/update")
def update_crosswalk(request: Request, body: UpdateRequest):
    """Apply manual edits from the review table to session crosswalk."""
    session = request.state.session
    df = session.get("crosswalk_df")
    if df is None:
        raise HTTPException(422, "No crosswalk results to update")

    # Index the DataFrame by precinct_report for fast lookup
    df = df.set_index("precinct_report", drop=False)

    for row_update in body.rows:
        pct = row_update.precinct_report
        if pct not in df.index:
            continue
        if row_update.manual_match is not None:
            df.loc[pct, "manual_match"] = row_update.manual_match
        if row_update.verified is not None:
            df.loc[pct, "verified"] = row_update.verified
        if row_update.notes is not None:
            df.loc[pct, "notes"] = row_update.notes
        if row_update.skip:
            df.loc[pct, "notes"] = (df.loc[pct, "notes"] or "") + " [SKIP]"
        if row_update.absentee:
            df.loc[pct, "notes"] = (df.loc[pct, "notes"] or "") + " [ABSENTEE]"

    df = df.reset_index(drop=True)
    session["crosswalk_df"] = df

    return {"status": "ok", "updated": len(body.rows)}
