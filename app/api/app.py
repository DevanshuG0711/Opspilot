"""OpsPilot's HTTP API and web page (R3c).

Viewers read incidents and reports; approvers also decide on proposed actions. A decision is
signed: the name comes from the verified token, never from the request body. The API never runs
an investigation or an action itself: a decision becomes a job that a worker carries out.
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Annotated

import jwt
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app.api.auth import TOKEN_LIFETIME, Principal, check_login, make_token, read_token
from app.api.ratelimit import RateLimiter
from app.domain.fixes import fix_thread
from app.domain.incidents import IncidentRecord
from app.domain.users import Role
from app.persistence.incidents import IncidentStore
from app.persistence.jobs import JobQueue
from app.persistence.users import UserStore

STATIC = Path(__file__).parent / "static"
# What a human may answer, per kind of request. code_fix arrives in R6 (pull requests).
DECISIONS = {"ops_action": ["approve", "reject"], "code_fix": ["review_accept", "accept", "reject"]}
YES = {"approve", "accept", "review_accept"}

SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",  # the browser must not guess file types
    "X-Frame-Options": "DENY",  # no embedding in other sites (clickjacking on Approve)
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",  # reports must not stay in shared caches
}
# Scripts and styles only from our own files: even if hostile text reached the page, the
# browser would refuse to run it as code.
CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self'; "
    "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
)


@dataclass
class ApiDeps:
    incidents: IncidentStore
    users: UserStore
    jobs: JobQueue
    investigation: Callable[[str], dict | None]  # thread id -> saved investigation state
    jwt_secret: str
    login_limit: RateLimiter = field(default_factory=lambda: RateLimiter(5, 60))  # per IP+name
    # per name from ANY IP: rotating IPs cannot brute-force one account
    name_limit: RateLimiter = field(default_factory=lambda: RateLimiter(10, 300))
    api_limit: RateLimiter = field(default_factory=lambda: RateLimiter(120, 60))  # per user
    # True only when a proxy we trust (Azure Container Apps ingress) is the sole way in
    behind_proxy: bool = False
    fix: Callable[[str], dict | None] = lambda thread: None  # R6e: thread id -> code-fix state


class LoginBody(BaseModel):
    username: str = Field(max_length=64)
    password: str = Field(max_length=256)


class DecisionBody(BaseModel):
    decision: str = Field(max_length=32)
    comment: str = Field(default="", max_length=500)


def stage(record: IncidentRecord, inv: dict | None, job: dict | None) -> str:
    """One line for the list: where this incident is right now."""
    if inv and inv.get("approval"):
        a = inv["approval"]
        done = inv.get("execution")
        result = f", executed: {done['status']}, verified: {done['verified']}" if done else ""
        return f"{'approved' if a['approved'] else 'rejected'} by {a['by']}{result}"
    if inv and inv["waiting_for_approval"]:
        return "waiting for a decision"
    if inv and inv.get("decision"):
        return f"reported, gate: {inv['decision']['status']}"
    if job:
        return f"investigation {job['status']}"
    return "not investigated"


def client_ip(request: Request, behind_proxy: bool) -> str:
    """The caller's IP. Behind Azure's ingress every request comes from the proxy, which adds
    the real IP at the END of X-Forwarded-For. A caller can write fake IPs at the start of that
    header, never at the end, so only the last entry is trusted."""
    forwarded = request.headers.get("x-forwarded-for", "")
    if behind_proxy and forwarded.strip():
        return forwarded.split(",")[-1].strip()
    return request.client.host if request.client else "unknown"


def create_app(deps: ApiDeps) -> FastAPI:
    app = FastAPI(title="OpsPilot")
    bearer = HTTPBearer(auto_error=False)

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers.update(SECURITY_HEADERS)
        if not request.url.path.startswith(("/docs", "/openapi")):
            response.headers["Content-Security-Policy"] = CSP
        return response

    Creds = Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]

    def principal(creds: Creds) -> Principal:
        unauthorized = {"WWW-Authenticate": "Bearer"}
        if creds is None:
            raise HTTPException(401, "sign in first", headers=unauthorized)
        try:
            who = read_token(deps.jwt_secret, creds.credentials)
        except jwt.InvalidTokenError:
            raise HTTPException(401, "invalid or expired sign-in", headers=unauthorized) from None
        if not deps.api_limit.allow(f"user:{who.username}"):
            raise HTTPException(429, "too many requests, slow down")
        return who

    Viewer = Annotated[Principal, Depends(principal)]  # any signed-in user

    def approver(who: Viewer) -> Principal:
        if who.role != Role.APPROVER:
            raise HTTPException(403, "only approvers can decide")
        return who

    Approver = Annotated[Principal, Depends(approver)]

    def load(incident_id: str) -> tuple[IncidentRecord, dict | None]:
        record = deps.incidents.get(incident_id)
        if record is None:
            raise HTTPException(404, "no such incident")
        return record, deps.investigation(record.thread_id) if record.thread_id else None

    def summary(record: IncidentRecord, inv: dict | None) -> dict:
        job = deps.jobs.find(f"investigate:{record.id}")
        return {
            "id": record.id,
            "status": record.status,
            "services": record.services,
            "opened_at": record.opened_at,
            "first_seen": record.first_seen,
            "last_seen": record.last_seen,
            "resolved_at": record.resolved_at,
            "symptoms": [t.reason for t in record.paging],
            "stage": stage(record, inv, job),
        }

    @app.get("/health")
    def health():
        return {"status": "ok"}

    @app.post("/api/login")
    def login(body: LoginBody, request: Request):
        name = body.username.lower()
        ip = client_ip(request, deps.behind_proxy)
        if not deps.name_limit.allow(name) or not deps.login_limit.allow(f"{ip}|{name}"):
            raise HTTPException(429, "too many sign-in attempts, wait a minute")
        user = deps.users.get(body.username)
        if not check_login(user, body.password):  # same answer for unknown user and bad password
            raise HTTPException(401, "wrong username or password")
        return {
            "access_token": make_token(deps.jwt_secret, user),
            "token_type": "bearer",
            "username": user.username,
            "role": user.role,
            "expires_in": int(TOKEN_LIFETIME.total_seconds()),
        }

    @app.get("/api/me")
    def me(who: Viewer):
        return who

    @app.get("/api/incidents")
    def incidents(who: Viewer):
        out = []
        for record in deps.incidents.recent(50):
            inv = deps.investigation(record.thread_id) if record.thread_id else None
            out.append(summary(record, inv))
        return out

    @app.get("/api/incidents/{incident_id}")
    def incident(incident_id: str, who: Viewer):
        record, inv = load(incident_id)
        fix = deps.fix(fix_thread(record.id))
        waiting = bool(inv and inv["waiting_for_approval"])
        kind = inv["request"].get("kind", "ops_action") if waiting else None
        return {
            **summary(record, inv),
            "problems": [
                {
                    "service": t.problem.service,
                    "kind": t.problem.kind,
                    "signature": t.problem.signature,  # log text: shown as text, never as HTML
                    "count": t.problem.count,
                    "decision": t.decision,
                }
                for t in record.problems
            ],
            "investigation": inv,
            "decisions": DECISIONS.get(kind, []) if who.role == Role.APPROVER else [],
            "fix": fix,
            "fix_loop": record.fix_loop,  # R6f: released? deployed? stayed gone?
            "postmortem": record.postmortem,  # R7b: facts + optional AI-generated explanation
            "fix_decisions": (
                DECISIONS["code_fix"]
                if fix and fix["waiting_for_approval"] and who.role == Role.APPROVER
                else []
            ),
        }

    @app.post("/api/incidents/{incident_id}/decision", status_code=202)
    def decide(incident_id: str, body: DecisionBody, who: Approver):
        record, inv = load(incident_id)
        if not inv or not inv["waiting_for_approval"]:
            raise HTTPException(409, "this incident is not waiting for a decision")
        allowed = DECISIONS.get(inv["request"].get("kind", "ops_action"), [])
        if body.decision not in allowed:
            raise HTTPException(422, f"decision must be one of {allowed}")
        answer = {
            "approved": body.decision in YES,
            "by": who.username,  # from the signed token, not from the request
            "comment": body.comment,
            "decision": body.decision,
        }
        job = deps.jobs.enqueue(
            "resume",
            {"incident_id": record.id, "thread_id": record.thread_id, "answer": answer},
            dedup_key=f"resume:{record.id}",  # the first decision wins, there is no second
        )
        if job is None:
            raise HTTPException(409, "a decision was already made for this incident")
        return {"status": "queued", "decision": body.decision, "by": who.username}

    @app.post("/api/incidents/{incident_id}/fix/decision", status_code=202)
    def decide_fix(incident_id: str, body: DecisionBody, who: Approver):
        """R6e: accept (pull request), review_accept (draft pull request) or reject a code fix."""
        record, _ = load(incident_id)
        fix = deps.fix(fix_thread(record.id))
        if not fix or not fix["waiting_for_approval"]:
            raise HTTPException(409, "no code fix is waiting for a decision")
        if body.decision not in DECISIONS["code_fix"]:
            raise HTTPException(422, f"decision must be one of {DECISIONS['code_fix']}")
        answer = {
            "approved": body.decision in YES,
            "by": who.username,  # from the signed token, not from the request
            "comment": body.comment,
            "decision": body.decision,
        }
        job = deps.jobs.enqueue(
            "resume",
            {"incident_id": record.id, "thread_id": fix_thread(record.id), "answer": answer},
            dedup_key=f"resume-fix:{record.id}",  # the first decision wins
        )
        if job is None:
            raise HTTPException(409, "a decision was already made for this code fix")
        return {"status": "queued", "decision": body.decision, "by": who.username}

    app.mount("/static", StaticFiles(directory=STATIC), name="static")

    @app.get("/")
    def page():
        return FileResponse(STATIC / "index.html")

    return app
