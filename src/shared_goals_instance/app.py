import json
import logging
import os
import re
import sqlite3
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import (
    Select,
    create_engine,
    event,
    func,
    or_,
    select,
    text,
)
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from shared_goals_instance.models import (
    AgentKey,
    Base,
    Commit,
    Contract,
    Goal,
    Instruction,
    Partner,
    PartnerGoal,
    Subscription,
    User,
)

TEST_AGENT_KEY_ID = "test-agent-key"
BOOTSTRAP_USER_ID = "00000000-0000-4000-8000-000000000001"
TEST_USER_ID = BOOTSTRAP_USER_ID
VALID_DIMENSIONS = ("faith", "will", "feeling", "mind")
DEFAULT_DIMENSION_ORDER = list(VALID_DIMENSIONS)
# Scheme + authority, no whitespace: enough to keep junk out of a URL that
# clients render as a link.
_PUBLIC_REPO_PATTERN = re.compile(r"^https?://\S+$")
logger = logging.getLogger("shared_goals_instance")


class GoalUpdate(BaseModel):
    """Fields a goal's owner may change; an unset or null field stays as it
    is. Every write carries the person's approval, like every other write."""

    user_approved: bool
    visibility: Literal["public", "personal"] | None = None
    description: str | None = None


class GoalCreate(BaseModel):
    goal_id: str | None = Field(default=None, min_length=1)
    title: str = Field(min_length=1)
    description: str = Field(min_length=1)
    visibility: Literal["public", "personal"]
    instance_id: str = "default"
    user_approved: bool


class ContractCreate(BaseModel):
    cadence: Literal["daily", "weekly", "monthly", "occasionally"]
    time_minutes: int | None = Field(default=None, ge=0)
    dimension: Literal["faith", "will", "feeling", "mind"]
    user_approved: bool


class ContractUpdate(BaseModel):
    time_minutes: int | None = Field(default=None, ge=0)
    is_active: bool | None = None
    user_approved: bool


class CommitCreate(BaseModel):
    time_minutes: int | None = Field(default=None, ge=0)
    kind: str = Field(default="report", pattern="^(report|planning)$")
    done: str | None = None
    next_step: str | None = None
    happy_moment: str | None = None
    is_public: bool = False
    source_ref: str | None = None
    user_approved: bool


class ProfileUpdate(BaseModel):
    # None clears the repo (user opts out of the /texts directory); anything
    # else must be a real http(s) URL so the directory only ever links out.
    public_repo: str | None = Field(default=None, max_length=512)

    @field_validator("public_repo")
    @classmethod
    def _validate_public_repo_url(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if not _PUBLIC_REPO_PATTERN.match(value):
            raise ValueError("public_repo must be an http(s) URL")
        return value


# Lowercase slug, as connectors are named: agent-forge, robbo.
_PARTNER_ID_PATTERN = r"^[a-z0-9][a-z0-9_-]{0,63}$"


class PartnerCreate(BaseModel):
    partner_id: str = Field(pattern=_PARTNER_ID_PATTERN)
    name: str = Field(min_length=1)
    description: str = Field(min_length=1)
    goal_ids: list[str] = Field(min_length=1)
    user_approved: bool


class SubscriptionCreate(BaseModel):
    partner_id: str = Field(min_length=1)
    user_approved: bool


class InstructionCreate(BaseModel):
    title: str = Field(min_length=1)
    body: str = Field(min_length=1)
    user_approved: bool


class InstructionUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1)
    body: str | None = Field(default=None, min_length=1)
    status: Literal["published"] | None = None
    user_approved: bool


class SeedGoalItem(BaseModel):
    goal_id: str = Field(min_length=1)
    title: str = Field(min_length=1)
    description: str = Field(min_length=1)
    hours_per_week: int = Field(ge=0)
    # The one sphere of the Contract the seed creates for this goal.
    dimension: Literal["faith", "will", "feeling", "mind"]
    next_steps: list[str] = Field(default_factory=list)


class SeedUserItem(BaseModel):
    id: str = Field(min_length=1)
    username: str = Field(min_length=1)
    display_name: str = Field(min_length=1)


class SeedPayload(BaseModel):
    user: SeedUserItem
    shared_goals: list[SeedGoalItem]


# The root page. A dashboard of the instance: the happy-moments graph with
# its total, the public goals, and links that say where the next step lives.
# One screen, no member data: the page fetches the public aggregates only.
LANDING_PAGE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Shared Goals</title>
<style>
  :root {
    --bg: #0d1117;
    --panel: #161b22;
    --border: #30363d;
    --text: #e6edf3;
    --muted: #8b949e;
    --accent: #7ee2b8;
    --accent-dim: rgba(126, 226, 184, 0.12);
    --mono: ui-monospace, SFMono-Regular, "SF Mono", Menlo, monospace;
  }
  * { box-sizing: border-box; }
  body {
    margin: 0;
    background:
      radial-gradient(1200px 500px at 70% -10%, rgba(126, 226, 184, 0.07), transparent),
      var(--bg);
    color: var(--text);
    font: 16px/1.6 -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto,
      Helvetica, Arial, sans-serif;
  }
  .wrap { max-width: 1040px; margin: 0 auto; padding: 0 24px 64px; }
  header {
    display: flex; flex-wrap: wrap; align-items: baseline; gap: 8px 20px;
    padding: 28px 0 20px; border-bottom: 1px solid var(--border);
  }
  header h1 { margin: 0; font-size: 22px; letter-spacing: 0.2px; }
  header h1 span { color: var(--accent); }
  nav { margin-left: auto; display: flex; gap: 18px; flex-wrap: wrap; }
  nav a { color: var(--muted); text-decoration: none; font-size: 14px; }
  nav a:hover { color: var(--accent); }
  .tagline { color: var(--muted); margin: 18px 0 0; max-width: 640px; }
  .cards { display: grid; grid-template-columns: 1fr 1fr; gap: 16px; margin-top: 28px; }
  @media (max-width: 760px) { .cards { grid-template-columns: 1fr; } }
  .card {
    background: var(--panel); border: 1px solid var(--border);
    border-radius: 12px; padding: 20px 22px;
  }
  .card.wide { grid-column: 1 / -1; }
  .label {
    font-size: 12px; font-weight: 600; letter-spacing: 0.12em;
    text-transform: uppercase; color: var(--muted);
  }
  .total { font-size: 44px; font-weight: 700; line-height: 1.1;
    margin: 6px 0 2px; font-variant-numeric: tabular-nums; }
  .total small { font-size: 15px; font-weight: 400; color: var(--muted); }
  svg { display: block; width: 100%; height: auto; }
  .goal { padding: 14px 0; border-top: 1px solid var(--border); }
  .goal:first-child { border-top: 0; padding-top: 4px; }
  .goal h3 { margin: 0 0 2px; font-size: 15px; }
  .goal h3 code {
    font-family: var(--mono); font-size: 12.5px; color: var(--accent);
    background: var(--accent-dim); border-radius: 6px; padding: 1px 7px;
    margin-right: 8px;
  }
  .goal p { margin: 2px 0 8px; color: var(--muted); font-size: 14px; }
  .bar { display: flex; align-items: center; gap: 10px; }
  .bar .track {
    flex: 1; height: 6px; border-radius: 3px;
    background: var(--accent-dim); overflow: hidden;
  }
  .bar .fill {
    height: 100%; border-radius: 3px;
    background: linear-gradient(90deg, rgba(126, 226, 184, 0.55), var(--accent));
    transition: width 0.6s ease;
  }
  .bar .count { font-size: 13px; color: var(--muted);
    font-variant-numeric: tabular-nums; white-space: nowrap; }
  .stats-line { display: flex; flex-wrap: wrap; align-items: center; gap: 6px 12px;
    margin-top: 8px; font-size: 13px; color: var(--muted); }
  .partner-chip { border: 1px solid var(--border); border-radius: 6px;
    padding: 1px 8px; }
  .partner-chip code { font-family: var(--mono); font-size: 12px;
    color: var(--accent); }
  .empty { color: var(--muted); font-size: 14px; }
  .spheres-row {
    display: flex; flex-wrap: wrap; gap: 28px;
    align-items: center; margin-top: 14px;
  }
  .spheres-row > div:first-child { flex: 0 0 240px; }
  .spheres-row > div:last-child { flex: 1; min-width: 150px; }
  .install-text {
    margin: 0; padding: 14px 16px; border-radius: 10px;
    background: #0a0d12; border: 1px solid var(--border);
    font-family: var(--mono); font-size: 13px; line-height: 1.7;
    color: var(--text); white-space: pre-wrap; overflow-x: auto;
  }
  .button {
    display: inline-block; padding: 8px 16px; border-radius: 8px;
    border: 1px solid var(--accent); color: var(--accent);
    text-decoration: none; font-size: 14px;
  }
  .button:hover { background: var(--accent-dim); }
  .copy {
    float: right; margin: -2px 0; padding: 3px 10px; border-radius: 6px;
    border: 1px solid var(--border); background: var(--panel);
    color: var(--muted); font-size: 12px; cursor: pointer;
  }
  .copy:hover { color: var(--accent); border-color: var(--accent); }
  footer { margin-top: 36px; color: var(--muted); font-size: 13px; }
  footer a { color: var(--muted); }
  footer a:hover { color: var(--accent); }
</style>
</head>
<body>
<div class="wrap">
  <header>
    <h1>Shared <span>Goals</span></h1>
    <nav>
      <a href="https://github.com/shared-goals/skill">Guide for people and agents</a>
      <a href="/docs">API docs</a>
      <a href="https://github.com/shared-goals/prd">PRD</a>
    </nav>
  </header>

  <p class="tagline">People move together toward common goals, each in the
  company of a personal AI agent. This instance stores goals, contracts,
  commits and instructions — and your agent talks to it through the API.</p>

  <div class="cards">
    <section class="card" id="happy-card">
      <div class="label">Happy moments</div>
      <div class="total"><span id="happy-total">0</span> <small>in total, over
      time — the moments people marked along the way</small></div>
      <div id="happy-chart" aria-label="Happy moments over time"></div>
    </section>

    <section class="card" id="spheres">
      <div class="label">Happy moments by sphere</div>
      <div class="spheres-row">
        <div id="sphere-pie"></div>
        <div id="sphere-legend"></div>
      </div>
    </section>

    <section class="card wide" id="join">
      <div class="label">Join these happy moments</div>
      <p class="tagline" style="margin: 8px 0 14px;">Want your own line on
      this chart? Ask the instance owner for a key, send the text below to
      your agent, and ask it to explain things and follow the instructions.</p>
      <pre class="install-text" id="install-text">Install Shared Goals for me.
Instance: <span id="instance-url"></span>
My agent key: &lt;KEY&gt;
Guide: https://github.com/shared-goals/skill#for-agents</pre>
      <p style="margin: 10px 0 0;"><a id="key-request" class="button"
        href="#" target="_blank" rel="noopener">Ask for a key →</a></p>
    </section>

    <section class="card wide">
      <div class="label">Public goals on this instance</div>
      <div id="public-goals">
        <p class="empty">Loading…</p>
      </div>
    </section>
  </div>

  <footer>
    Start with the <a href="https://github.com/shared-goals/skill">guide for
    people and agents</a>. The API is described at <a href="/docs">/docs</a>,
    and the product concept lives in the
    <a href="https://github.com/shared-goals/prd">Shared Goals PRD</a>.
  </footer>
</div>

<script>
(function () {
  "use strict";
  var W = 720, H = 190, PAD_L = 34, PAD_R = 12, PAD_T = 14, PAD_B = 24;

  function el(name, attrs, text) {
    var node = document.createElementNS("http://www.w3.org/2000/svg", name);
    for (var key in attrs) node.setAttribute(key, attrs[key]);
    if (text !== undefined) node.textContent = text;
    return node;
  }

  function drawChart(timeline, total) {
    var box = document.getElementById("happy-chart");
    box.textContent = "";
    var svg = el("svg", { viewBox: "0 0 " + W + " " + H, role: "img" });
    var inner_w = W - PAD_L - PAD_R, inner_h = H - PAD_T - PAD_B;
    var max_y = Math.max(total, 1);
    var y = function (v) { return PAD_T + inner_h * (1 - v / max_y); };
    var n = timeline.length;
    var x = function (i) {
      return n < 2 ? PAD_L + inner_w / 2 : PAD_L + inner_w * i / (n - 1);
    };

    var defs = el("defs", {});
    var grad = el("linearGradient", { id: "fill", x1: 0, y1: 0, x2: 0, y2: 1 });
    grad.appendChild(el("stop",
      { offset: "0%", "stop-color": "#7ee2b8", "stop-opacity": "0.28" }));
    grad.appendChild(el("stop",
      { offset: "100%", "stop-color": "#7ee2b8", "stop-opacity": "0.02" }));
    defs.appendChild(grad);
    svg.appendChild(defs);

    [0, max_y / 2, max_y].forEach(function (v) {
      svg.appendChild(el("line", { x1: PAD_L, x2: W - PAD_R, y1: y(v), y2: y(v),
        stroke: "#21262d", "stroke-width": 1 }));
      svg.appendChild(el("text", { x: PAD_L - 6, y: y(v) + 4, "text-anchor": "end",
        "font-size": 10, fill: "#8b949e" }, String(Math.round(v))));
    });

    if (n === 0) {
      svg.appendChild(el("text", { x: W / 2, y: H / 2, "text-anchor": "middle",
        "font-size": 13, fill: "#8b949e" }, "No happy moments yet"));
      box.appendChild(svg);
      return;
    }

    var d = "", area = "M " + x(0) + " " + y(0);
    timeline.forEach(function (point, i) {
      d += (i === 0 ? "M " : " L ") + x(i) + " " + y(point.total);
      area += " L " + x(i) + " " + y(point.total);
    });
    area += " L " + x(n - 1) + " " + y(0) + " L " + x(0) + " " + y(0) + " Z";
    svg.appendChild(el("path", { d: area, fill: "url(#fill)" }));
    svg.appendChild(el("path", { d: d, fill: "none", stroke: "#7ee2b8",
      "stroke-width": 2, "stroke-linejoin": "round" }));
    timeline.forEach(function (point, i) {
      var dot = el("circle", { cx: x(i), cy: y(point.total), r: 3,
        fill: "#0d1117", stroke: "#7ee2b8", "stroke-width": 1.5 });
      var tip = el("title", {}, point.date + ": " + point.total +
        " (+" + point.count + ")");
      dot.appendChild(tip);
      svg.appendChild(dot);
    });
    svg.appendChild(el("text", { x: PAD_L, y: H - 6, "font-size": 10, fill: "#8b949e" },
      timeline[0].date));
    svg.appendChild(el("text", { x: W - PAD_R, y: H - 6, "text-anchor": "end",
      "font-size": 10, fill: "#8b949e" }, timeline[n - 1].date));
    box.appendChild(svg);
  }

  function drawGoals(goals) {
    var list = document.getElementById("public-goals");
    list.textContent = "";
    if (!goals.length) {
      var p = document.createElement("p");
      p.className = "empty";
      p.textContent = "No public goals yet.";
      list.appendChild(p);
      return;
    }
    var max = Math.max.apply(null, goals.map(function (g) { return g.happy_moments; }));
    goals.forEach(function (goal) {
      var row = document.createElement("div");
      row.className = "goal";
      var head = document.createElement("h3");
      var code = document.createElement("code");
      code.textContent = goal.goal_id;
      head.appendChild(code);
      head.appendChild(document.createTextNode(goal.title));
      var desc = document.createElement("p");
      desc.textContent = goal.description || "";
      var bar = document.createElement("div");
      bar.className = "bar";
      var track = document.createElement("div");
      track.className = "track";
      var fill = document.createElement("div");
      fill.className = "fill";
      var share = max ? goal.happy_moments / max : 0;
      fill.style.width = Math.max(share * 100, goal.happy_moments ? 3 : 0) + "%";
      track.appendChild(fill);
      var count = document.createElement("span");
      count.className = "count";
      count.textContent = goal.happy_moments + " happy moments";
      bar.appendChild(track);
      bar.appendChild(count);
      row.appendChild(head);
      row.appendChild(desc);
      row.appendChild(bar);
      var meta = document.createElement("div");
      meta.className = "stats-line";
      var members = document.createElement("span");
      members.textContent = goal.joined_members +
        (goal.joined_members === 1 ? " joined member" : " joined members");
      meta.appendChild(members);
      if (goal.partners && goal.partners.length) {
        var label = document.createElement("span");
        label.textContent = "Partners:";
        meta.appendChild(label);
        goal.partners.forEach(function (p) {
          var chip = document.createElement("span");
          chip.className = "partner-chip";
          var pcode = document.createElement("code");
          pcode.textContent = p.partner_id;
          chip.appendChild(pcode);
          var subs = p.subscribers || 0;
          chip.appendChild(document.createTextNode(
            " · " + subs + (subs === 1 ? " subscriber" : " subscribers")));
          chip.title = p.name;
          meta.appendChild(chip);
        });
      }
      row.appendChild(meta);
      list.appendChild(row);
    });
  }

  var SPHERE_COLORS = {
    faith: "#7ee2b8", will: "#f0b37e", feeling: "#e79cc9", mind: "#82aaff"
  };
  function drawSpheres(spheres) {
    if (!spheres || !spheres.length) {
      document.getElementById("spheres").parentNode.removeChild(
        document.getElementById("spheres"));
      document.getElementById("happy-card").className = "card wide";
      return;
    }
    var total = spheres.reduce(function (sum, row) {
      return sum + row.happy_moments;
    }, 0);
    var SIZE = 300, R = 130, HOLE = 72, CX = SIZE / 2, CY = SIZE / 2;
    function sector(row, start) {
      var frac = row.happy_moments / total;
      var end = start + frac * 2 * Math.PI;
      var large = frac > 0.5 ? 1 : 0;
      function pt(angle, r) {
        return [(CX + r * Math.sin(angle)).toFixed(2),
                (CY - r * Math.cos(angle)).toFixed(2)];
      }
      var p1 = pt(start, R), p2 = pt(end, R),
          q2 = pt(end, HOLE), q1 = pt(start, HOLE);
      return {
        d: "M " + p1.join(" ") + " A " + R + " " + R + " 0 " + large +
           " 1 " + p2.join(" ") + " L " + q2.join(" ") +
           " A " + HOLE + " " + HOLE + " 0 " + large + " 0 " +
           q1.join(" ") + " Z",
        end: end
      };
    }
    var svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("viewBox", "0 0 " + SIZE + " " + SIZE);
    svg.setAttribute("width", "100%");
    var start = 0;
    spheres.forEach(function (row) {
      var arc = sector(row, start);
      var sectorEl = document.createElementNS(
        "http://www.w3.org/2000/svg", "path");
      sectorEl.setAttribute("d", arc.d);
      sectorEl.setAttribute("fill", SPHERE_COLORS[row.sphere] || "#8b949e");
      sectorEl.setAttribute("fill-opacity", "0.88");
      sectorEl.setAttribute("stroke", "#0d1117");
      sectorEl.setAttribute("stroke-width", "2");
      var tip = document.createElementNS("http://www.w3.org/2000/svg", "title");
      tip.textContent = row.sphere + ": " + row.happy_moments;
      sectorEl.appendChild(tip);
      svg.appendChild(sectorEl);
      start = arc.end;
    });
    var totalEl = document.createElementNS("http://www.w3.org/2000/svg", "text");
    totalEl.setAttribute("x", CX); totalEl.setAttribute("y", CY - 6);
    totalEl.setAttribute("text-anchor", "middle");
    totalEl.setAttribute("font-size", "34");
    totalEl.setAttribute("font-weight", "700");
    totalEl.setAttribute("fill", "#e6edf3");
    totalEl.textContent = total;
    svg.appendChild(totalEl);
    var subEl = document.createElementNS("http://www.w3.org/2000/svg", "text");
    subEl.setAttribute("x", CX); subEl.setAttribute("y", CY + 18);
    subEl.setAttribute("text-anchor", "middle");
    subEl.setAttribute("font-size", "11");
    subEl.setAttribute("fill", "#8b949e");
    subEl.textContent = "happy moments";
    svg.appendChild(subEl);
    document.getElementById("sphere-pie").appendChild(svg);

    var legend = document.getElementById("sphere-legend");
    spheres.forEach(function (row) {
      var line = document.createElement("div");
      line.style.cssText = "display:flex;align-items:center;gap:10px;" +
        "padding:7px 0;border-bottom:1px solid #21262d;";
      var dot = document.createElement("span");
      dot.style.cssText = "width:11px;height:11px;border-radius:3px;" +
        "flex:0 0 11px;background:" +
        (SPHERE_COLORS[row.sphere] || "#8b949e") + ";";
      var name = document.createElement("span");
      name.style.cssText = "flex:1;font-size:14px;text-transform:capitalize;";
      name.textContent = row.sphere;
      var count = document.createElement("span");
      count.style.cssText = "color:var(--muted);font-size:13px;" +
        "font-variant-numeric:tabular-nums;";
      count.textContent = row.happy_moments + " · " +
        Math.round(100 * row.happy_moments / total) + "%";
      line.appendChild(dot); line.appendChild(name); line.appendChild(count);
      legend.appendChild(line);
    });
  }

  fetch("/api/v1/public/stats")
    .then(function (response) { return response.json(); })
    .then(function (stats) {
      document.getElementById("happy-total").textContent = stats.total_happy_moments;
      drawChart(stats.timeline, stats.total_happy_moments);
      drawGoals(stats.public_goals);
      drawSpheres(stats.spheres);
      var join = document.getElementById("join");
      document.getElementById("instance-url").textContent = location.origin;
      var ask = document.getElementById("key-request");
      if (stats.key_request_url) {
        ask.href = stats.key_request_url;
      } else {
        ask.parentNode.removeChild(ask);
      }
      var copy = document.createElement("button");
      copy.className = "copy";
      copy.textContent = "Copy";
      copy.addEventListener("click", function () {
        navigator.clipboard.writeText(
          document.getElementById("install-text").innerText
        ).then(function () { copy.textContent = "Copied"; });
      });
      document.getElementById("install-text").parentNode.insertBefore(copy,
        document.getElementById("install-text"));
    })
    .catch(function () {
      document.getElementById("public-goals").textContent =
        "Stats are unavailable right now.";
      var join = document.getElementById("join");
      if (join) join.parentNode.removeChild(join);
    });
})();
</script>
</body>
</html>
"""


def create_app(database_url: str = "sqlite:///shared_goals.db") -> FastAPI:
    connect_args = (
        {"check_same_thread": False} if database_url.startswith("sqlite") else {}
    )
    engine = create_engine(database_url, connect_args=connect_args)
    session_factory = sessionmaker(bind=engine, expire_on_commit=False)
    Base.metadata.create_all(bind=engine)
    _ensure_commit_schema(engine, database_url)
    _ensure_user_public_repo(engine, database_url)
    _ensure_contract_dimension(engine, database_url)
    _ensure_goal_scope(engine, database_url)
    _ensure_partner_profile(engine, database_url)
    # Bring tables migrated by the legacy steps above to the exact model
    # schema (foreign keys, CHECKs, NOT NULL, indexes), once.
    if database_url.startswith("sqlite") and ":memory:" not in database_url:
        _sync_schema_to_metadata(database_url)

    # SQLite checks foreign keys per connection and defaults them to OFF.
    # Attached after migrations so legacy DROP/RENAME steps never cascade.
    # checkout covers connections the pool already held.
    if database_url.startswith("sqlite"):

        @event.listens_for(engine, "checkout")
        def _enable_foreign_keys(dbapi_connection, _record, _proxy):
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

    _bootstrap_default_user(session_factory)
    # The instance reads its owner's settings from the .env beside its
    # database; the process environment wins when a key is set there too.
    settings: dict[str, str] = {}
    db_path = database_url.split("sqlite:///", 1)[-1] or "shared_goals.db"
    # An in-memory database has no file beside it: tests stay isolated from
    # the repository's own .env.
    env_file = None if db_path == ":memory:" else Path(db_path).parent / ".env"
    if env_file is not None and env_file.is_file():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                key, _, value = line.partition("=")
                settings.setdefault(key.strip(), value.strip())
    settings.update(os.environ)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        yield
        engine.dispose()

    app = FastAPI(title="Shared Goals Instance", lifespan=lifespan)

    @app.exception_handler(IntegrityError)
    async def _integrity_error_response(
        _request: Request, _exc: IntegrityError
    ) -> JSONResponse:
        return JSONResponse(
            status_code=409,
            content={"detail": {"code": "constraint_violation"}},
        )

    @app.get("/", include_in_schema=False)
    def landing_page() -> HTMLResponse:
        """The front door: a person or an agent lands here first."""
        return HTMLResponse(LANDING_PAGE)

    # Exposed so tests can open the same tmp database file to stage rows that
    # no seed endpoint can produce (extra users for the /texts directory).
    app.state.database_url = database_url
    app.state.session_factory = session_factory

    def get_session() -> Iterator[Session]:
        with session_factory() as session:
            yield session

    def user_id_from_agent_key(
        agent_key_id: str | None = Header(default=None, alias="X-Agent-Key-Id"),
        session: Session = Depends(get_session),
    ) -> str:
        # A missing header must read as "no key" (401), not as a pydantic
        # validation error (422): the auth contract is uniform for every route.
        if agent_key_id is None:
            raise HTTPException(status_code=401, detail={"code": "invalid_agent_key"})
        agent_key = session.get(AgentKey, agent_key_id)
        if agent_key is None or not agent_key.is_active:
            raise HTTPException(status_code=401, detail={"code": "invalid_agent_key"})
        return agent_key.user_id

    @app.get(
        "/api/v1/public/stats",
        tags=["public"],
        summary="Public adoption aggregates: happy moments and public goals",
    )
    def get_public_stats(session: Session = Depends(get_session)) -> dict[str, object]:
        """What a stranger may see: happy-moment counts and public goals with
        their joined-member counts and partner connectors — never happy-moment
        texts, member identities or private goals."""
        happy_moment = func.trim(Commit.happy_moment) != ""
        day = func.date(Commit.created_at)
        counts = dict(
            session.execute(
                select(day, func.count())
                .where(Commit.happy_moment.is_not(None), happy_moment)
                .group_by(day)
                .order_by(day)
            ).all()
        )
        timeline: list[dict[str, object]] = []
        total = 0
        for date, count in counts.items():
            total += count
            timeline.append({"date": date, "count": count, "total": total})
        happy_by_goal, members_by_goal, partners_by_goal = _goal_metrics(session)
        public_rows = session.execute(
            select(Goal.row_id, Goal.id, Goal.title, Goal.description)
            .where(Goal.owner_user_id.is_(None))
        ).all()
        return {
            "total_happy_moments": total,
            "timeline": timeline,
            "public_goals": [
                {
                    "goal_id": goal_id,
                    "title": title,
                    "description": description,
                    "happy_moments": int(happy_by_goal.get(row_id, 0)),
                    # Members with an active Contract; names never travel.
                    "joined_members": int(members_by_goal.get(row_id, 0)),
                    "partners": partners_by_goal.get(row_id, []),
                }
                for row_id, goal_id, title, description in sorted(
                    public_rows,
                    key=lambda row: (
                        -int(happy_by_goal.get(row[0], 0)),
                        row[1],
                    ),
                )
            ],
            # Where to ask for a key, from the owner's settings; None keeps
            # the dashboard quiet about it.
            "key_request_url": settings.get("SG_KEY_REQUEST_URL"),
            # Happy moments per sphere, through the contract each commit
            # belongs to; a sphere with no moments has no sector.
            "spheres": [
                {"sphere": sphere or "unknown", "happy_moments": count}
                for sphere, count in session.execute(
                    select(Contract.dimension, func.count(Commit.id))
                    .join(Commit, Commit.contract_id == Contract.id)
                    .where(
                        Commit.happy_moment.is_not(None),
                        func.trim(Commit.happy_moment) != "",
                    )
                    .group_by(Contract.dimension)
                    .order_by(func.count(Commit.id).desc(), Contract.dimension)
                )
            ],
        }

    @app.get("/api/v1/goals")
    def list_goals(
        query: str | None = Query(default=None),
        # Catalog reads are agent-facing: every route behind the public
        # ingress demands an agent key. A member sees the public goals and
        # the member's own private goals, never another member's.
        user_id: str = Depends(user_id_from_agent_key),
        session: Session = Depends(get_session),
    ) -> dict[str, list[dict[str, object]]]:
        statement: Select[tuple[Goal]] = select(Goal).where(
            or_(Goal.owner_user_id.is_(None), Goal.owner_user_id == user_id)
        )
        if query:
            pattern = f"%{query}%"
            statement = statement.where(
                or_(Goal.title.ilike(pattern), Goal.description.ilike(pattern))
            )
        goals = session.scalars(statement.order_by(Goal.created_at)).all()
        happy_by_goal, members_by_goal, partners_by_goal = _goal_metrics(session)
        return {
            "goals": [
                {
                    **_goal_response(goal),
                    "happy_moments": int(happy_by_goal.get(goal.row_id, 0)),
                    "joined_members": int(members_by_goal.get(goal.row_id, 0)),
                    "partners": partners_by_goal.get(goal.row_id, []),
                }
                for goal in goals
            ]
        }

    @app.post("/api/v1/goals", status_code=201)
    def create_goal(
        payload: GoalCreate,
        user_id: str = Depends(user_id_from_agent_key),
        session: Session = Depends(get_session),
    ) -> dict[str, object]:
        _require_user_approval(payload.user_approved)
        goal_id = _goal_id(payload.goal_id)
        owner = None if payload.visibility == "public" else user_id
        if _goal_in_scope(session, goal_id, owner) is not None:
            raise HTTPException(status_code=409, detail={"code": "goal_exists"})
        moderation_status = _moderation_status(
            payload.title, payload.description, payload.visibility
        )
        goal = Goal(
            row_id=str(uuid4()),
            id=goal_id,
            owner_user_id=owner,
            title=payload.title,
            description=payload.description,
            visibility=payload.visibility,
            instance_id=payload.instance_id,
            moderation_status=moderation_status,
            created_at=datetime.now(UTC),
        )
        session.add(goal)
        try:
            session.commit()
        except IntegrityError as error:
            # Two agents racing on one id: the unique index decides.
            session.rollback()
            raise HTTPException(
                status_code=409, detail={"code": "goal_exists"}
            ) from error
        return _goal_response(goal)

    @app.get("/api/v1/contracts")
    def list_contracts(
        user_id: str = Depends(user_id_from_agent_key),
        session: Session = Depends(get_session),
    ) -> dict[str, list[dict[str, object]]]:
        statement = _active_contract_statement(user_id)
        rows = session.execute(statement).all()
        return {
            "contracts": [
                _compass_contract_response(contract, goal, session)
                for contract, goal in rows
            ]
        }

    @app.get("/api/v1/compass/next-steps")
    def list_compass_next_steps(
        user_id: str = Depends(user_id_from_agent_key),
        session: Session = Depends(get_session),
    ) -> dict[str, list[dict[str, object]]]:
        rows = session.execute(_active_contract_statement(user_id)).all()
        next_steps = []
        for contract, goal in rows:
            commit = _latest_next_step_commit(session, contract.id)
            if commit is None:
                continue
            next_steps.append(_compass_next_step_response(contract, goal, commit))
        return {"next_steps": next_steps}

    @app.get("/api/v1/compass/shared-goals")
    def get_compass_shared_goals(
        user_id: str = Depends(user_id_from_agent_key),
        session: Session = Depends(get_session),
    ) -> dict[str, object]:
        last_fed_by_dimension = _dimension_last_fed_map(session, user_id)
        hunger_order = _dimension_hunger_order(
            last_fed_by_dimension,
            DEFAULT_DIMENSION_ORDER,
        )
        hunger_rank = {dimension: idx for idx, dimension in enumerate(hunger_order)}
        statement = _active_contract_statement(user_id)
        rows = session.execute(statement).all()
        groups: dict[str, list[dict[str, object]]] = {
            dim: [] for dim in VALID_DIMENSIONS
        }

        for contract, goal in rows:
            latest_commit = _latest_commit_for_contract(session, contract.id)
            published = _instruction_responses(
                session, _published_instructions(session, contract.id)
            )
            next_step_text = (
                str(latest_commit.next_step or "").strip() if latest_commit else ""
            )
            # A Contract enters the compass with no Commit yet, a next step, or
            # an Instruction the member has not completed. A goal just joined
            # has no Commit: it must be in the compass, or the member cannot
            # write its first step under it.
            open_instructions = [i for i in published if i["status"] != "completed"]
            has_nothing_open = not next_step_text and not open_instructions
            if latest_commit is not None and has_nothing_open:
                continue

            # The sphere is the member's own choice on the Contract. A Contract
            # without a valid sphere (a legacy row whose goal had none) has no
            # place in the compass.
            if contract.dimension not in hunger_rank:
                continue

            assigned_dimension = str(contract.dimension)

            item = {
                "contract_id": contract.id,
                "goal_id": goal.id,
                "goal_tag": f"#{goal.id}",
                "goal_title": goal.title,
                "visibility": goal.visibility,
                "contract": {
                    "cadence": contract.cadence,
                    "time_minutes": contract.time_minutes,
                },
                "next_step_text": next_step_text,
                "happy_moment": latest_commit.happy_moment if latest_commit else None,
                "instructions": published,
            }
            groups[assigned_dimension].append(item)

        dimensions = [
            {
                "dimension": dim,
                "goals": groups[dim],
                "last_fed_at": _iso_or_none(last_fed_by_dimension.get(dim)),
            }
            for dim in hunger_order
        ]
        return {
            "generated_at": datetime.now(UTC).isoformat(),
            "dimension_order": hunger_order,
            "hunger_diagnostics": [
                {
                    "dimension": dim,
                    "last_fed_at": _iso_or_none(last_fed_by_dimension.get(dim)),
                }
                for dim in hunger_order
            ],
            "dimensions": dimensions,
            "drafts": _owner_drafts(session, user_id),
        }

    @app.post("/api/v1/admin/seed-mvp")
    def seed_mvp(
        user_id: str = Depends(user_id_from_agent_key),
        session: Session = Depends(get_session),
    ) -> dict[str, object]:
        if os.environ.get("SHARED_GOALS_ENABLE_SEED_ENDPOINT", "").strip() != "1":
            raise HTTPException(
                status_code=503,
                detail={
                    "code": "seed_endpoint_disabled",
                    "message": "Seed endpoint is temporarily disabled.",
                },
            )
        payload = _load_seed_payload()
        if payload.user.id != user_id:
            raise HTTPException(
                status_code=422,
                detail={
                    "code": "seed_user_mismatch",
                    "message": "Seed user.id must match authenticated user.",
                },
            )
        created = _seed_mvp_entities(
            session,
            user_id,
            payload.user,
            payload.shared_goals,
        )
        return created

    @app.patch("/api/v1/goals/{goal_id}")
    def update_goal(
        goal_id: str,
        payload: GoalUpdate,
        user_id: str = Depends(user_id_from_agent_key),
        session: Session = Depends(get_session),
    ) -> dict[str, object]:
        """Edit a goal's description or visibility. A private goal is edited
        by its owner, a public one by the instance's owner; the same approval
        and moderation rules as at creation apply."""
        _require_user_approval(payload.user_approved)
        goal = _goal_for_editor(session, goal_id, user_id)
        new_visibility = payload.visibility or goal.visibility
        if payload.description is not None:
            goal.description = payload.description
        if new_visibility == "public":
            # Catalog text passes moderation whenever the goal is public, not
            # only on the way in.
            goal.moderation_status = _moderation_status(
                goal.title, goal.description, "public"
            )
            if goal.owner_user_id is not None:
                if (
                    _goal_in_scope(
                        session, goal.id, None, exclude_row_id=goal.row_id
                    )
                    is not None
                ):
                    raise HTTPException(
                        status_code=409, detail={"code": "goal_exists"}
                    )
                goal.owner_user_id = None
        else:
            # A private goal lives in its owner's scope: visibility and owner
            # never disagree.
            goal.owner_user_id = user_id
        goal.visibility = new_visibility
        try:
            session.commit()
        except IntegrityError as error:
            # Two agents publishing one id at once: the index decides.
            session.rollback()
            raise HTTPException(
                status_code=409, detail={"code": "goal_exists"}
            ) from error
        return _goal_response(goal)

    @app.post("/api/v1/goals/{goal_id}/contracts", status_code=201)
    def create_contract(
        goal_id: str,
        payload: ContractCreate,
        user_id: str = Depends(user_id_from_agent_key),
        session: Session = Depends(get_session),
    ) -> dict[str, object]:
        _require_user_approval(payload.user_approved)
        goal = _resolve_goal(session, goal_id, user_id)
        if goal is None:
            raise HTTPException(status_code=404, detail={"code": "goal_not_found"})
        joined = session.scalars(
            select(Contract).where(
                Contract.user_id == user_id,
                Contract.goal_row_id == goal.row_id,
                Contract.is_active.is_(True),
            )
        ).first()
        if joined is not None:
            raise HTTPException(status_code=409, detail={"code": "contract_exists"})

        contract = Contract(
            id=str(uuid4()),
            goal_row_id=goal.row_id,
            user_id=user_id,
            cadence=payload.cadence,
            time_minutes=payload.time_minutes,
            dimension=payload.dimension,
            is_active=True,
            created_at=datetime.now(UTC),
        )
        session.add(contract)
        try:
            session.commit()
        except IntegrityError as error:
            # Two concurrent joins both passed the pre-check: the partial
            # unique index ux_contracts_one_active let only one through.
            session.rollback()
            raise HTTPException(
                status_code=409, detail={"code": "contract_exists"}
            ) from error
        return _contract_response(contract, session)

    @app.patch("/api/v1/contracts/{contract_id}")
    def update_contract(
        contract_id: str,
        payload: ContractUpdate,
        user_id: str = Depends(user_id_from_agent_key),
        session: Session = Depends(get_session),
    ) -> dict[str, object]:
        _require_user_approval(payload.user_approved)
        contract = session.get(Contract, contract_id)
        if contract is None or contract.user_id != user_id:
            raise HTTPException(status_code=404, detail={"code": "contract_not_found"})

        if "time_minutes" in payload.model_fields_set:
            _apply_time_reduction(contract, payload.time_minutes)
        if payload.is_active is not None:
            contract.is_active = payload.is_active

        session.commit()
        return _contract_response(contract, session)

    @app.post("/api/v1/contracts/{contract_id}/commits", status_code=201)
    def create_commit(
        contract_id: str,
        payload: CommitCreate,
        user_id: str = Depends(user_id_from_agent_key),
        session: Session = Depends(get_session),
    ) -> dict[str, object]:
        _require_user_approval(payload.user_approved)
        contract = _contract_for_user(session, contract_id, user_id)
        # No fallback: a commit records what the client actually reported. A
        # planning commit sends done=None and must stay NULL, otherwise the feed
        # shows phantom completed work inherited from the previous next_step.
        commit = Commit(
            id=str(uuid4()),
            contract_id=contract.id,
            time_minutes=payload.time_minutes,
            kind=payload.kind,
            done=payload.done,
            next_step=payload.next_step,
            happy_moment=str(payload.happy_moment or "").strip() or None,
            is_public=payload.is_public,
            source_ref=payload.source_ref,
            created_at=datetime.now(UTC),
        )
        session.add(commit)
        try:
            session.commit()
        except SQLAlchemyError as exc:
            session.rollback()
            logger.exception(
                "commit_persist_failed contract_id=%s user_id=%s source_ref=%s",
                contract_id,
                user_id,
                payload.source_ref,
            )
            raise HTTPException(
                status_code=500,
                detail={
                    "code": "commit_persist_failed",
                    "message": "Failed to persist commit.",
                },
            ) from exc
        return _commit_response(commit)

    @app.get("/api/v1/contracts/{contract_id}/advice")
    def get_contract_advice(
        contract_id: str,
        user_id: str = Depends(user_id_from_agent_key),
        session: Session = Depends(get_session),
    ) -> dict[str, object]:
        contract = _contract_for_user(session, contract_id, user_id)
        goal = session.get(Goal, contract.goal_row_id)
        if goal is None:
            raise HTTPException(status_code=404, detail={"code": "goal_not_found"})

        subscription = session.get(Subscription, contract.id)
        instructions = _published_instructions(session, contract.id)
        # A recommendation is an Instruction the member has not answered yet.
        proposed = [
            instruction
            for instruction in instructions
            if _member_status(session, instruction) == "proposed"
        ]
        recommendations = [instruction.body for instruction in proposed]
        return {
            "contract_id": contract.id,
            "goal_id": goal.id,
            "partner_id": subscription.partner_id if subscription else None,
            "advice_text": (
                recommendations[0]
                if recommendations
                else f"We recommend choosing one small next step for {goal.title}."
            ),
            "recommended_next_steps": recommendations,
            "source": "partner" if recommendations else "platform",
            "instructions": _instruction_responses(session, instructions),
        }

    @app.post("/api/v1/partners", status_code=201)
    def create_partner(
        payload: PartnerCreate,
        user_id: str = Depends(user_id_from_agent_key),
        session: Session = Depends(get_session),
    ) -> dict[str, object]:
        _require_user_approval(payload.user_approved)
        if session.get(Partner, payload.partner_id) is not None:
            raise HTTPException(status_code=409, detail={"code": "partner_exists"})
        goal_row_ids: list[str] = []
        for goal_id in payload.goal_ids:
            goal = _resolve_goal(session, goal_id, user_id)
            if goal is None:
                raise HTTPException(status_code=404, detail={"code": "goal_not_found"})
            if goal.owner_user_id is not None:
                # A partner serves public goals only.
                raise HTTPException(status_code=422, detail={"code": "goal_not_public"})
            goal_row_ids.append(goal.row_id)
        partner = Partner(
            id=payload.partner_id,
            owner_user_id=user_id,
            name=payload.name,
            description=payload.description,
            created_at=datetime.now(UTC),
        )
        for goal_row_id in goal_row_ids:
            session.add(PartnerGoal(partner_id=partner.id, goal_row_id=goal_row_id))
        session.add(partner)
        session.commit()
        return _partner_response(partner)

    @app.get("/api/v1/goals/{goal_id}/partners")
    def list_goal_partners(
        goal_id: str,
        _user_id: str = Depends(user_id_from_agent_key),
        session: Session = Depends(get_session),
    ) -> dict[str, list[dict[str, object]]]:
        """The partners of one goal with name and description: what a member
        reads before a subscription. The caller's own partner is left out:
        nobody subscribes to the connector of their own user."""
        goal = _resolve_goal(session, goal_id, _user_id)
        if goal is None:
            raise HTTPException(status_code=404, detail={"code": "goal_not_found"})
        statement = (
            select(Partner)
            .join(PartnerGoal, PartnerGoal.partner_id == Partner.id)
            .where(
                PartnerGoal.goal_row_id == goal.row_id,
                Partner.owner_user_id != _user_id,
            )
            .order_by(Partner.created_at)
        )
        return {
            "partners": [
                {
                    "partner_id": partner.id,
                    "name": partner.name or partner.id,
                    "description": partner.description or "",
                }
                for partner in session.scalars(statement)
            ]
        }

    @app.post("/api/v1/contracts/{contract_id}/subscription", status_code=201)
    def create_subscription(
        contract_id: str,
        payload: SubscriptionCreate,
        user_id: str = Depends(user_id_from_agent_key),
        session: Session = Depends(get_session),
    ) -> dict[str, object]:
        _require_user_approval(payload.user_approved)
        contract = _contract_for_user(session, contract_id, user_id)
        if session.get(Partner, payload.partner_id) is None:
            raise HTTPException(status_code=404, detail={"code": "partner_not_found"})
        if session.get(Subscription, contract.id) is not None:
            raise HTTPException(status_code=409, detail={"code": "subscription_exists"})
        subscription = Subscription(
            contract_id=contract.id,
            partner_id=payload.partner_id,
            created_at=datetime.now(UTC),
        )
        session.add(subscription)
        session.commit()
        return _subscription_response(subscription)

    @app.get("/api/v1/partners/{partner_id}/subscriptions")
    def list_partner_subscriptions(
        partner_id: str,
        commits_since: str | None = Query(default=None),
        user_id: str = Depends(user_id_from_agent_key),
        session: Session = Depends(get_session),
    ) -> dict[str, object]:
        partner = _partner_for_owner(session, partner_id, user_id)
        since = _commits_since(commits_since)
        statement = (
            select(Subscription, Contract, User)
            .join(Contract, Contract.id == Subscription.contract_id)
            .join(User, User.id == Contract.user_id)
            .where(Subscription.partner_id == partner.id)
            .order_by(Subscription.created_at)
        )
        result = []
        for _subscription, contract, member in session.execute(statement).all():
            commits = select(Commit).where(Commit.contract_id == contract.id)
            if since is not None:
                commits = commits.where(Commit.created_at > since)
            found = session.scalars(commits.order_by(Commit.created_at)).all()
            goal = session.get(Goal, contract.goal_row_id)
            result.append(
                {
                    "contract_id": contract.id,
                    "member": {
                        "username": member.username,
                        "display_name": member.display_name,
                        "public_repo": member.public_repo,
                    },
                    "goal": _goal_response(goal) if goal is not None else None,
                    "commits": [_commit_response(commit) for commit in found],
                }
            )
        return {"count": len(result), "result": result}

    @app.post("/api/v1/contracts/{contract_id}/instructions", status_code=201)
    def create_instruction(
        contract_id: str,
        payload: InstructionCreate,
        user_id: str = Depends(user_id_from_agent_key),
        session: Session = Depends(get_session),
    ) -> dict[str, object]:
        _require_user_approval(payload.user_approved)
        partner = _subscription_partner_for_owner(session, contract_id, user_id)
        instruction = Instruction(
            id=str(uuid4()),
            contract_id=contract_id,
            partner_id=partner.id,
            title=payload.title,
            body=payload.body,
            status="draft",
            created_at=datetime.now(UTC),
            published_at=None,
        )
        session.add(instruction)
        session.commit()
        return _instruction_response(instruction, "draft")

    @app.patch("/api/v1/instructions/{instruction_id}")
    def update_instruction(
        instruction_id: str,
        payload: InstructionUpdate,
        user_id: str = Depends(user_id_from_agent_key),
        session: Session = Depends(get_session),
    ) -> dict[str, object]:
        _require_user_approval(payload.user_approved)
        instruction = session.get(Instruction, instruction_id)
        partner = session.get(Partner, instruction.partner_id) if instruction else None
        if partner is None or partner.owner_user_id != user_id:
            raise HTTPException(
                status_code=404, detail={"code": "instruction_not_found"}
            )
        if instruction is None or instruction.status != "draft":
            raise HTTPException(
                status_code=409, detail={"code": "instruction_not_draft"}
            )
        if payload.title is not None:
            instruction.title = payload.title
        if payload.body is not None:
            instruction.body = payload.body
        if payload.status == "published":
            instruction.status = "published"
            instruction.published_at = datetime.now(UTC)
        session.commit()
        return _instruction_responses(session, [instruction])[0]

    @app.get("/api/v1/contracts/{contract_id}/instructions")
    def list_contract_instructions(
        contract_id: str,
        user_id: str = Depends(user_id_from_agent_key),
        session: Session = Depends(get_session),
    ) -> dict[str, object]:
        contract = _contract_for_user(session, contract_id, user_id)
        instructions = _published_instructions(session, contract.id)
        return {
            "count": len(instructions),
            "result": _instruction_responses(session, instructions),
        }

    @app.get("/api/v1/me")
    def get_me(
        user_id: str = Depends(user_id_from_agent_key),
        session: Session = Depends(get_session),
    ) -> dict[str, object]:
        # A valid key always maps to a user (FK), but a hand-edited database can
        # break that invariant, so the lookup still needs a 404 path.
        user = session.get(User, user_id)
        if user is None:
            raise HTTPException(status_code=404, detail={"code": "user_not_found"})
        return _profile_response(user)

    @app.patch("/api/v1/me")
    def update_me(
        payload: ProfileUpdate,
        user_id: str = Depends(user_id_from_agent_key),
        session: Session = Depends(get_session),
    ) -> dict[str, object]:
        user = session.get(User, user_id)
        if user is None:
            raise HTTPException(status_code=404, detail={"code": "user_not_found"})

        if "public_repo" in payload.model_fields_set:
            # Explicit null clears the value: the user leaves the text directory.
            user.public_repo = payload.public_repo

        session.commit()
        return _profile_response(user)

    @app.get("/api/v1/texts")
    def list_texts(
        _user_id: str = Depends(user_id_from_agent_key),
        session: Session = Depends(get_session),
    ) -> dict[str, list[dict[str, object]]]:
        # The directory is agent-facing like every other route, but it exposes
        # identity + repo URL only: no user id, no goals, no commits.
        statement = (
            select(User.username, User.display_name, User.public_repo)
            .where(User.public_repo.is_not(None))
            .order_by(User.username)
        )
        rows = session.execute(statement).all()
        return {
            "texts": [
                {
                    "username": username,
                    "display_name": display_name,
                    "public_repo": public_repo,
                }
                for username, display_name, public_repo in rows
            ]
        }

    return app


def _moderation_status(title: str, description: str, visibility: str) -> str:
    text = f"{title} {description}".lower()
    competitive_terms = ("beat everyone", "rank people", "ranking", "competition")
    is_competitive = any(term in text for term in competitive_terms)
    if visibility == "public" and is_competitive:
        raise HTTPException(
            status_code=422,
            detail={
                "code": "public_goal_rejected",
                "reason": "competitive public goals are outside MVP scope",
            },
        )
    return "approved"


def _require_user_approval(user_approved: bool) -> None:
    if not user_approved:
        raise HTTPException(status_code=422, detail={"code": "user_approval_required"})


def _goal_id(goal_id: str | None) -> str:
    if goal_id is None:
        return str(uuid4())
    normalized = goal_id.strip().removeprefix("#")
    if not normalized:
        raise HTTPException(status_code=422, detail={"code": "invalid_goal_id"})
    return normalized


def _goal_in_scope(
    session: Session,
    goal_id: str,
    owner: str | None,
    exclude_row_id: str | None = None,
) -> Goal | None:
    """The goal this id names in one scope: the owner's private goal, or the
    public catalog when owner is None."""
    scope = Goal.owner_user_id == owner if owner else Goal.owner_user_id.is_(None)
    statement = select(Goal).where(Goal.id == goal_id, scope)
    if exclude_row_id is not None:
        statement = statement.where(Goal.row_id != exclude_row_id)
    return session.scalar(statement)


def _resolve_goal(session: Session, goal_id: str, user_id: str) -> Goal | None:
    """The goal an id names for this caller: the caller's own private goal
    first, then the public catalog. Another person's private goal is not
    found at all."""
    return _goal_in_scope(session, goal_id, user_id) or _goal_in_scope(
        session, goal_id, None
    )


def _goal_for_editor(session: Session, goal_id: str, user_id: str) -> Goal:
    """The goal this member may edit: their own private goal, or any public
    goal for the instance's owner."""
    goal = _resolve_goal(session, goal_id, user_id)
    if goal is None:
        raise HTTPException(status_code=404, detail={"code": "goal_not_found"})
    if not (
        goal.owner_user_id == user_id
        or (goal.owner_user_id is None and user_id == BOOTSTRAP_USER_ID)
    ):
        raise HTTPException(status_code=403, detail={"code": "not_goal_owner"})
    return goal


def _active_contract_statement(user_id: str) -> Select[tuple[Contract, Goal]]:
    """The caller's active contracts with their goals, oldest first."""
    return (
        select(Contract, Goal)
        .join(Goal, Contract.goal_row_id == Goal.row_id)
        .where(Contract.user_id == user_id, Contract.is_active.is_(True))
        .order_by(Contract.created_at)
    )


def _columns_of(connection: Any, table: str) -> set[str]:
    """Column names of one table; an empty set when it does not exist."""
    return {
        row[1] for row in connection.execute(text(f"PRAGMA table_info({table})"))
    }


def _goal_metrics(
    session: Session,
) -> tuple[dict[str, int], dict[str, int], dict[str, list[dict[str, object]]]]:
    """Per-goal happy moments, active joining members and partner connectors,
    keyed by `Goal.row_id`. One source for `/public/stats` and `GET /goals`.
    Separate grouped queries keep contracts, members and connectors from
    fanning out and multiplying counts."""
    happy_by_goal = dict(
        session.execute(
            select(Contract.goal_row_id, func.count(Commit.id))
            .join(Commit, Commit.contract_id == Contract.id)
            .where(
                Commit.happy_moment.is_not(None),
                func.trim(Commit.happy_moment) != "",
            )
            .group_by(Contract.goal_row_id)
        ).all()
    )
    members_by_goal = dict(
        session.execute(
            select(
                Contract.goal_row_id,
                func.count(func.distinct(Contract.user_id)),
            )
            .where(Contract.is_active.is_(True))
            .group_by(Contract.goal_row_id)
        ).all()
    )
    subscribers_by_goal_partner = {
        (goal_row_id, partner_id): count
        for goal_row_id, partner_id, count in session.execute(
            select(
                Contract.goal_row_id,
                Subscription.partner_id,
                func.count(),
            )
            .join(Contract, Contract.id == Subscription.contract_id)
            .where(Contract.is_active.is_(True))
            .group_by(Contract.goal_row_id, Subscription.partner_id)
        )
    }
    partners_by_goal: dict[str, list[dict[str, object]]] = {}
    for goal_row_id, partner_id, partner_name in session.execute(
        select(PartnerGoal.goal_row_id, Partner.id, Partner.name)
        .join(Partner, Partner.id == PartnerGoal.partner_id)
        .order_by(Partner.name, Partner.id)
    ):
        partners_by_goal.setdefault(goal_row_id, []).append(
            {
                "partner_id": partner_id,
                "name": partner_name or partner_id,
                # Active subscriptions to this connector on THIS goal; a
                # member has one active Contract per goal, so this is also the
                # number of subscribing people on the goal.
                "subscribers": int(
                    subscribers_by_goal_partner.get((goal_row_id, partner_id), 0)
                ),
            }
        )
    return happy_by_goal, members_by_goal, partners_by_goal


def _goal_response(goal: Goal) -> dict[str, object]:
    return {
        "goal_id": goal.id,
        "title": goal.title,
        "description": goal.description,
        "visibility": goal.visibility,
        "instance_id": goal.instance_id,
        "moderation_status": goal.moderation_status,
        "created_at": goal.created_at.isoformat(),
    }


def _apply_time_reduction(contract: Contract, time_minutes: int | None) -> None:
    if (
        contract.time_minutes is not None
        and time_minutes is not None
        and time_minutes > contract.time_minutes
    ):
        raise HTTPException(
            status_code=422,
            detail={"code": "contract_time_increase_not_supported"},
        )
    contract.time_minutes = time_minutes


def _contract_response(contract: Contract, session: Session) -> dict[str, object]:
    goal = session.get(Goal, contract.goal_row_id)
    return {
        "contract_id": contract.id,
        "goal_id": goal.id if goal else contract.goal_row_id,
        "user_id": contract.user_id,
        "cadence": contract.cadence,
        "time_minutes": contract.time_minutes,
        "dimension": contract.dimension,
        "is_active": contract.is_active,
        "created_at": contract.created_at.isoformat(),
    }


def _compass_contract_response(
    contract: Contract,
    goal: Goal,
    session: Session,
) -> dict[str, object]:
    return {
        "contract_id": contract.id,
        "goal_id": goal.id,
        "goal_tag": f"#{goal.id}",
        "goal_title": goal.title,
        "visibility": goal.visibility,
        "cadence": contract.cadence,
        "time_minutes": contract.time_minutes,
        "dimension": contract.dimension,
        "is_active": contract.is_active,
        "latest_next_step": _latest_next_step(session, contract.id),
    }


def _compass_next_step_response(
    contract: Contract,
    goal: Goal,
    commit: Commit,
) -> dict[str, object]:
    return {
        "contract_id": contract.id,
        "goal_id": goal.id,
        "goal_tag": f"#{goal.id}",
        "goal_title": goal.title,
        "next_step": commit.next_step,
        "cadence": contract.cadence,
        "time_minutes": contract.time_minutes,
        "happy_moment": commit.happy_moment,
        "source": "platform",
    }


def _contract_for_user(session: Session, contract_id: str, user_id: str) -> Contract:
    contract = session.get(Contract, contract_id)
    if contract is None or contract.user_id != user_id:
        raise HTTPException(status_code=404, detail={"code": "contract_not_found"})
    return contract


def _latest_next_step(session: Session, contract_id: str) -> str | None:
    commit = _latest_next_step_commit(session, contract_id)
    return commit.next_step if commit is not None else None


def _latest_next_step_commit(session: Session, contract_id: str) -> Commit | None:
    statement = (
        select(Commit)
        .where(Commit.contract_id == contract_id, Commit.next_step.is_not(None))
        .order_by(Commit.created_at.desc())
        .limit(1)
    )
    return session.scalar(statement)


def _latest_commit_for_contract(session: Session, contract_id: str) -> Commit | None:
    statement = (
        select(Commit)
        .where(Commit.contract_id == contract_id)
        .order_by(Commit.created_at.desc())
        .limit(1)
    )
    return session.scalar(statement)


def _bootstrap_default_user(session_factory: sessionmaker[Session]) -> None:
    with session_factory() as session:
        user = session.get(User, TEST_USER_ID)
        if user is None:
            session.add(
                User(
                    id=TEST_USER_ID,
                    username="bongiozzo",
                    display_name="bongiozzo (I Am)",
                    created_at=datetime.now(UTC),
                )
            )
        agent_key = session.get(AgentKey, TEST_AGENT_KEY_ID)
        if agent_key is None:
            session.add(
                AgentKey(
                    id=TEST_AGENT_KEY_ID,
                    user_id=TEST_USER_ID,
                    is_active=True,
                    created_at=datetime.now(UTC),
                )
            )
        session.commit()


def _dimension_last_fed_map(
    session: Session,
    user_id: str,
) -> dict[str, datetime | None]:
    last_fed: dict[str, datetime | None] = {dim: None for dim in VALID_DIMENSIONS}
    statement = (
        select(Contract.dimension, Commit.created_at)
        .join(Commit, Commit.contract_id == Contract.id)
        .where(Contract.user_id == user_id)
        .order_by(Commit.created_at.desc())
    )
    for dimension, created_at in session.execute(statement).all():
        dim = str(dimension or "").strip().lower()
        if dim not in last_fed:
            continue
        if last_fed[dim] is None:
            last_fed[dim] = created_at
    return last_fed


def _dimension_hunger_order(
    last_fed: dict[str, datetime | None],
    base_order: list[str],
) -> list[str]:

    index_map = {dim: idx for idx, dim in enumerate(base_order)}

    def sort_key(dimension: str) -> tuple[int, datetime, int]:
        ts = last_fed.get(dimension)
        if ts is None:
            return (0, datetime.min.replace(tzinfo=UTC), index_map.get(dimension, 99))
        return (1, ts, index_map.get(dimension, 99))

    return sorted(list(VALID_DIMENSIONS), key=sort_key)


def _iso_or_none(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def _load_seed_payload() -> SeedPayload:
    seed_path_raw = os.environ.get("SHARED_GOALS_MVP_SEED_FILE", "seed.json")
    seed_path = Path(seed_path_raw).expanduser()
    try:
        raw = seed_path.read_text(encoding="utf-8")
    except OSError as exc:
        raise HTTPException(
            status_code=422,
            detail={
                "code": "seed_file_missing",
                "message": f"Seed file not readable: {seed_path}",
            },
        ) from exc

    try:
        parsed = json.loads(raw)
    except ValueError as exc:
        raise HTTPException(
            status_code=422,
            detail={
                "code": "seed_file_invalid_json",
                "message": "Seed file is not valid JSON.",
            },
        ) from exc

    try:
        payload = SeedPayload.model_validate(parsed)
    except Exception as exc:
        raise HTTPException(
            status_code=422,
            detail={
                "code": "seed_file_invalid_schema",
                "message": "Seed file does not match schema.",
            },
        ) from exc
    return payload


def _seed_mvp_entities(
    session: Session,
    user_id: str,
    seed_user: SeedUserItem,
    shared_goals: list[SeedGoalItem],
) -> dict[str, object]:
    now = datetime.now(UTC)
    user = session.get(User, user_id)
    user_created = 0
    user_updated = 0
    if user is None:
        session.add(
            User(
                id=user_id,
                username=seed_user.username,
                display_name=seed_user.display_name,
                created_at=now,
            )
        )
        user_created = 1
    else:
        changed = False
        if user.username != seed_user.username:
            user.username = seed_user.username
            changed = True
        if user.display_name != seed_user.display_name:
            user.display_name = seed_user.display_name
            changed = True
        if changed:
            user_updated = 1

    goals_created = 0
    contracts_created = 0
    commits_created = 0
    commits_removed = 0

    for item in shared_goals:
        goal_id = item.goal_id
        goal = _goal_in_scope(session, goal_id, user_id)
        if goal is None:
            goal = Goal(
                row_id=str(uuid4()),
                id=goal_id,
                owner_user_id=user_id,
                title=item.title,
                description=item.description,
                visibility="personal",
                instance_id="default",
                moderation_status="approved",
                created_at=now,
            )
            session.add(goal)
            goals_created += 1

        contract = session.scalar(
            select(Contract)
            .where(
                Contract.goal_row_id == goal.row_id,
                Contract.user_id == user_id,
                Contract.is_active.is_(True),
            )
            .order_by(Contract.created_at.desc())
            .limit(1)
        )
        if contract is None:
            contract = Contract(
                id=str(uuid4()),
                goal_row_id=goal.row_id,
                user_id=user_id,
                cadence="weekly",
                time_minutes=int(item.hours_per_week) * 60,
                dimension=item.dimension,
                is_active=True,
                created_at=now,
            )
            session.add(contract)
            session.flush()
            contracts_created += 1

        existing_commits = session.scalars(
            select(Commit)
            .where(Commit.contract_id == contract.id)
            .order_by(Commit.created_at)
        ).all()
        multiline_steps = "\n".join(
            step
            for step in (str(next_step).strip() for next_step in item.next_steps)
            if step
        ).strip()
        canonical_commit_count = 0
        for commit in existing_commits:
            if (
                str(commit.next_step or "").strip() == multiline_steps
                and str(commit.done or "").strip() == ""
            ):
                canonical_commit_count += 1

        has_only_canonical = (
            multiline_steps
            and len(existing_commits) == 1
            and canonical_commit_count == 1
        )

        if has_only_canonical:
            continue

        for commit in existing_commits:
            session.delete(commit)
            commits_removed += 1

        if multiline_steps:
            session.add(
                Commit(
                    id=str(uuid4()),
                    contract_id=contract.id,
                    time_minutes=None,
                    done=None,
                    next_step=multiline_steps,
                    happy_moment=None,
                    is_public=False,
                    source_ref="seed:mvp",
                    created_at=now,
                )
            )
            commits_created += 1

    session.commit()
    return {
        "user_id": user_id,
        "user_created": user_created,
        "user_updated": user_updated,
        "goals_created": goals_created,
        "contracts_created": contracts_created,
        "commits_created": commits_created,
        "commits_removed": commits_removed,
    }


def _profile_response(user: User) -> dict[str, object]:
    return {
        "id": user.id,
        "username": user.username,
        "display_name": user.display_name,
        "public_repo": user.public_repo,
    }


def _partner_response(partner: Partner) -> dict[str, object]:
    partner_goals = [row.goal.id for row in partner.goals]
    return {
        "partner_id": partner.id,
        "owner_user_id": partner.owner_user_id,
        "name": partner.name,
        "description": partner.description,
        "goal_ids": sorted(partner_goals),
        "created_at": partner.created_at.isoformat(),
    }


def _subscription_response(subscription: Subscription) -> dict[str, object]:
    return {
        "contract_id": subscription.contract_id,
        "partner_id": subscription.partner_id,
        "created_at": subscription.created_at.isoformat(),
    }


def _partner_for_owner(session: Session, partner_id: str, user_id: str) -> Partner:
    """The partner when the caller owns it; anyone else sees it as missing."""
    partner = session.get(Partner, partner_id)
    if partner is None or partner.owner_user_id != user_id:
        raise HTTPException(status_code=404, detail={"code": "partner_not_found"})
    return partner


def _subscription_partner_for_owner(
    session: Session, contract_id: str, user_id: str
) -> Partner:
    """The partner through which the caller may write Instructions for a Contract:
    the Contract's subscription must point to a partner the caller owns."""
    subscription = session.get(Subscription, contract_id)
    if subscription is None:
        raise HTTPException(status_code=404, detail={"code": "subscription_not_found"})
    partner = session.get(Partner, subscription.partner_id)
    if partner is None or partner.owner_user_id != user_id:
        raise HTTPException(status_code=403, detail={"code": "partner_not_owned"})
    return partner


def _commits_since(raw: str | None) -> datetime | None:
    """`commits_since` as an aware datetime (a bare timestamp is taken as UTC)."""
    if raw is None or not raw.strip():
        return None
    try:
        since = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        since = None
    if since is None:
        raise HTTPException(status_code=422, detail={"code": "invalid_commits_since"})
    return since if since.tzinfo else since.replace(tzinfo=UTC)


def _published_instructions(session: Session, contract_id: str) -> list[Instruction]:
    statement = (
        select(Instruction)
        .where(
            Instruction.contract_id == contract_id,
            Instruction.status == "published",
        )
        .order_by(Instruction.published_at)
    )
    return list(session.scalars(statement).all())


def _owner_drafts(session: Session, user_id: str) -> list[dict[str, object]]:
    """The caller's drafts for members' Contracts. A draft is a request to the
    partner owner, not a step of the owner's goals: every draft is listed with
    its goal and its member, whatever Contracts the owner has."""
    statement = (
        select(Instruction, Contract, Goal, User)
        .join(Contract, Contract.id == Instruction.contract_id)
        .join(Goal, Goal.row_id == Contract.goal_row_id)
        .join(User, User.id == Contract.user_id)
        .join(Partner, Partner.id == Instruction.partner_id)
        .where(Partner.owner_user_id == user_id, Instruction.status == "draft")
        .order_by(Instruction.created_at)
    )
    return [
        {
            **_instruction_response(instruction, "draft"),
            "goal_id": goal.id,
            "goal_title": goal.title,
            "member": {
                "username": member.username,
                "display_name": member.display_name,
            },
        }
        for instruction, _contract, goal, member in session.execute(statement).all()
    ]


def _member_status(session: Session, instruction: Instruction) -> str:
    """What the member did with a published Instruction, read from Commits that
    refer to it: proposed (nothing yet), accepted (a planning Commit) or
    completed (a report Commit)."""
    source_ref = f"instruction:{instruction.id}"
    kinds = set(
        session.scalars(
            select(Commit.kind).where(
                Commit.contract_id == instruction.contract_id,
                Commit.source_ref == source_ref,
            )
        ).all()
    )
    if "report" in kinds:
        return "completed"
    if "planning" in kinds:
        return "accepted"
    return "proposed"


def _instruction_response(instruction: Instruction, status: str) -> dict[str, object]:
    return {
        "instruction_id": instruction.id,
        "contract_id": instruction.contract_id,
        "partner_id": instruction.partner_id,
        "title": instruction.title,
        "body": instruction.body,
        "status": status,
        "created_at": instruction.created_at.isoformat(),
        "published_at": (
            instruction.published_at.isoformat() if instruction.published_at else None
        ),
    }


def _instruction_responses(
    session: Session, instructions: list[Instruction]
) -> list[dict[str, object]]:
    return [
        _instruction_response(
            instruction,
            "draft"
            if instruction.status == "draft"
            else _member_status(session, instruction),
        )
        for instruction in instructions
    ]


def _commit_response(commit: Commit) -> dict[str, object]:
    return {
        "commit_id": commit.id,
        "contract_id": commit.contract_id,
        "time_minutes": commit.time_minutes,
        "done": commit.done,
        "next_step": commit.next_step,
        "kind": commit.kind,
        "happy_moment": commit.happy_moment,
        "is_public": commit.is_public,
        "created_at": commit.created_at.isoformat(),
    }


def _norm_ddl(sql: str) -> str:
    return re.sub(r"\s+", " ", sql.replace('"', "")).strip().lower()


def _expected_sqlite_schema() -> tuple[dict[str, str], dict[str, list[str]]]:
    """`CREATE TABLE` and `CREATE INDEX` statements as `Base.metadata` writes
    them, read from a fresh in-memory database (never hand-maintained)."""
    meta_engine = create_engine("sqlite://")
    try:
        Base.metadata.create_all(meta_engine)
        with meta_engine.connect() as connection:
            rows = connection.exec_driver_sql(
                "SELECT type, name, tbl_name, sql FROM sqlite_master"
                " WHERE sql IS NOT NULL AND name NOT LIKE 'sqlite_%'"
                " ORDER BY name"
            ).fetchall()
    finally:
        meta_engine.dispose()

    tables = {name: sql for kind, name, _tbl, sql in rows if kind == "table"}
    indexes: dict[str, list[str]] = {}
    for kind, _name, tbl, sql in rows:
        if kind == "index":
            indexes.setdefault(tbl, []).append(sql)
    return tables, indexes


def _rebuild_sqlite_table(
    db: sqlite3.Connection,
    table: str,
    create_sql: str,
    index_sqls: list[str],
) -> None:
    """Recreate one table with the metadata's DDL and copy rows by column name
    (explicit columns, so old column order or column names do not matter)."""
    old_cols = {
        row[1] for row in db.execute(f'PRAGMA table_info("{table}")')
    }
    cols = [col.name for col in Base.metadata.tables[table].columns]
    missing = [col for col in cols if col not in old_cols]
    if missing:
        raise RuntimeError(
            f"Cannot rebuild {table}: missing columns {missing}"
        )
    col_list = ", ".join(f'"{col}"' for col in cols)
    migration_table = f"{table}__migration"
    migration_ddl = re.sub(
        r"^CREATE TABLE\s+\S+",
        f'CREATE TABLE "{migration_table}"',
        create_sql,
        count=1,
    )
    db.execute(migration_ddl)
    db.execute(
        f'INSERT INTO "{migration_table}" ({col_list})'
        f' SELECT {col_list} FROM "{table}"'
    )
    db.execute(f'DROP TABLE "{table}"')
    db.execute(
        f'ALTER TABLE "{migration_table}" RENAME TO "{table}"'
    )
    for index_sql in index_sqls:
        db.execute(index_sql)


def _sync_schema_to_metadata(database_url: str) -> None:
    """Rebuild any SQLite table whose definition or index set differs from
    `Base.metadata`, in one transaction, leaving legacy orphan rows intact.

    SQLite has no ALTER TABLE ADD CONSTRAINT: the table is rebuilt while the
    foreign-key pragma is off on this dedicated connection. PRAGMA foreign_keys
    is per connection, so other pool connections are untouched.
    """
    path = database_url.split("sqlite:///", 1)[-1]
    expected_tables, expected_indexes = _expected_sqlite_schema()

    db = sqlite3.connect(path, isolation_level=None)
    try:
        db.execute("PRAGMA foreign_keys=OFF")
        db.execute("BEGIN IMMEDIATE")
        try:
            rows = db.execute(
                "SELECT type, name, tbl_name, sql FROM sqlite_master"
                " WHERE sql IS NOT NULL AND name NOT LIKE 'sqlite_%'"
            ).fetchall()
            actual_tables = {
                name: sql for kind, name, _tbl, sql in rows if kind == "table"
            }
            actual_indexes: dict[str, list[str]] = {}
            for kind, _name, tbl, sql in rows:
                if kind == "index":
                    actual_indexes.setdefault(tbl, []).append(sql)

            for table in sorted(expected_tables):
                expected_sig = (
                    _norm_ddl(expected_tables[table]),
                    sorted(
                        _norm_ddl(s)
                        for s in expected_indexes.get(table, [])
                    ),
                )
                actual_sig = (
                    _norm_ddl(actual_tables.get(table, "")),
                    sorted(
                        _norm_ddl(s)
                        for s in actual_indexes.get(table, [])
                    ),
                )
                if actual_sig == expected_sig:
                    continue
                _rebuild_sqlite_table(
                    db,
                    table,
                    expected_tables[table],
                    expected_indexes.get(table, []),
                )
            db.execute("COMMIT")
        except Exception:
            db.execute("ROLLBACK")
            raise
    finally:
        db.close()


def _ensure_user_public_repo(engine, database_url: str) -> None:
    if not database_url.startswith("sqlite"):
        return

    with engine.begin() as connection:
        columns = _columns_of(connection, "users")
        if "public_repo" not in columns:
            # NULL on existing rows: a user who never set a repo publishes
            # nothing, so the backfill needs no value.
            connection.execute(text("ALTER TABLE users ADD COLUMN public_repo TEXT"))


def _ensure_goal_scope(engine, database_url: str) -> None:
    """Scope goal ids once, for old databases: a private goal is unique inside
    its owner's scope, a public goal is unique across the instance.

    The old table keyed goals by id alone. The rebuild gives every goal a
    surrogate `row_id`, moves each personal goal into its owner's scope (the
    instance's bootstrap user), and repoints contracts and partner_goals at
    `row_id`, renaming their `goal_id` column. A rerun finds `row_id` in
    place and changes nothing.
    """
    if not database_url.startswith("sqlite"):
        return

    with engine.begin() as connection:
        columns = _columns_of(connection, "goals")
        if "row_id" in columns:
            return
        tables = {
            row[0]
            for row in connection.execute(
                text("SELECT name FROM sqlite_master WHERE type = 'table'")
            )
        }
        if "goals" not in tables:
            return  # A fresh database: create_all makes the new shape.

        rows = connection.execute(
            text(
                "SELECT id, title, description, visibility, instance_id, "
                "moderation_status, created_at FROM goals"
            )
        ).mappings()
        row_ids: dict[str, str] = {}
        goal_rows = []
        for row in rows:
            # Every personal goal of an old database belongs to the instance's
            # bootstrap user; public goals keep no owner.
            owner = BOOTSTRAP_USER_ID if row["visibility"] == "personal" else None
            row_ids[row["id"]] = str(uuid4())
            goal_rows.append(
                {
                    "row_id": row_ids[row["id"]],
                    "id": row["id"],
                    "owner_user_id": owner,
                    "title": row["title"],
                    "description": row["description"],
                    "visibility": row["visibility"],
                    "instance_id": row["instance_id"],
                    "moderation_status": row["moderation_status"],
                    "created_at": row["created_at"],
                }
            )
        connection.execute(text("DROP TABLE goals"))
        connection.execute(
            text(
                "CREATE TABLE goals ("
                "row_id VARCHAR(32) PRIMARY KEY, id VARCHAR(32) NOT NULL, "
                "owner_user_id VARCHAR(32) REFERENCES users (id), "
                "title VARCHAR(32) NOT NULL, description VARCHAR(32) NOT NULL, "
                "visibility VARCHAR(32) NOT NULL, instance_id VARCHAR(32) NOT NULL, "
                "moderation_status VARCHAR(32) NOT NULL, created_at DATETIME NOT NULL)"
            )
        )
        connection.execute(
            text(
                "CREATE UNIQUE INDEX ux_goals_public_id ON goals (id) "
                "WHERE owner_user_id IS NULL"
            )
        )
        connection.execute(
            text(
                "CREATE UNIQUE INDEX ux_goals_private_scope "
                "ON goals (owner_user_id, id) WHERE owner_user_id IS NOT NULL"
            )
        )
        connection.execute(
            text(
                "INSERT INTO goals (row_id, id, owner_user_id, title, description, "
                "visibility, instance_id, moderation_status, created_at) "
                "VALUES (:row_id, :id, :owner_user_id, :title, :description, "
                ":visibility, :instance_id, :moderation_status, :created_at)"
            ),
            goal_rows,
        )
        for table in ("contracts", "partner_goals"):
            if table not in tables:
                continue
            # create_all may already have made the new shape for a table the
            # old database lacked; only an old-shape table needs repointing.
            if "goal_id" not in _columns_of(connection, table):
                continue
            pairs = [
                {"new": row_ids[old], "old": old}
                for old in connection.execute(
                    text(f"SELECT DISTINCT goal_id FROM {table}")
                ).scalars()
                if old in row_ids
            ]
            if pairs:
                connection.execute(
                    text(f"UPDATE {table} SET goal_id = :new WHERE goal_id = :old"),
                    pairs,
                )
            connection.execute(
                text(f"ALTER TABLE {table} RENAME COLUMN goal_id TO goal_row_id")
            )


def _ensure_partner_profile(engine, database_url: str) -> None:
    """Name and description of a partner. NULL on existing rows until they are
    written to the row. The goals of a partner live in `partner_goals`, a table
    `create_all` makes: a partner with no row there is offered to nobody."""
    if not database_url.startswith("sqlite"):
        return

    with engine.begin() as connection:
        columns = _columns_of(connection, "partners")
        for column in ("name", "description"):
            if column not in columns:
                connection.execute(
                    text(f"ALTER TABLE partners ADD COLUMN {column} TEXT")
                )


def _ensure_contract_dimension(engine, database_url: str) -> None:
    """Move the sphere from the Goal to the Contract, once, for old databases.

    Each existing Contract takes one sphere of its goal (the alphabetically
    first of the goal's spheres); then the goal's sphere table is dropped. A
    rerun finds the column in place and changes nothing.
    """
    if not database_url.startswith("sqlite"):
        return

    with engine.begin() as connection:
        columns = _columns_of(connection, "contracts")
        tables = {
            row[0]
            for row in connection.execute(
                text("SELECT name FROM sqlite_master WHERE type = 'table'")
            )
        }
        if "dimension" not in columns:
            connection.execute(
                text("ALTER TABLE contracts ADD COLUMN dimension VARCHAR")
            )
        if "goal_dimensions" in tables:
            connection.execute(
                text(
                    """
                    UPDATE contracts
                    SET dimension = (
                        SELECT MIN(goal_dimensions.dimension)
                        FROM goal_dimensions
                        WHERE goal_dimensions.goal_id = contracts.goal_id
                    )
                    WHERE dimension IS NULL
                    """
                )
            )
            connection.execute(text("DROP TABLE goal_dimensions"))


def _ensure_commit_schema(engine, database_url: str) -> None:
    if not database_url.startswith("sqlite"):
        return

    with engine.begin() as connection:
        columns = _columns_of(connection, "commits")
        if "happy_moment" not in columns:
            connection.execute(
                text("ALTER TABLE commits ADD COLUMN happy_moment VARCHAR")
            )
        if "kind" not in columns:
            # Existing rows read as reports: only a commit that says it is
            # planning is one, so the DEFAULT backfills history correctly.
            connection.execute(
                text(
                    "ALTER TABLE commits ADD COLUMN kind "
                    "VARCHAR NOT NULL DEFAULT 'report'"
                )
            )

        needs_legacy_migration = "is_happy_moment" in columns or "skill_tag" in columns
        if needs_legacy_migration:
            connection.execute(
                text(
                    """
                    CREATE TABLE commits_new (
                        id VARCHAR NOT NULL,
                        contract_id VARCHAR NOT NULL,
                        time_minutes INTEGER,
                        done VARCHAR,
                        next_step VARCHAR,
                        happy_moment VARCHAR,
                        is_public BOOLEAN NOT NULL,
                        source_ref VARCHAR,
                        created_at DATETIME NOT NULL,
                        PRIMARY KEY (id),
                        FOREIGN KEY(contract_id) REFERENCES contracts (id)
                        ON DELETE CASCADE
                    )
                    """
                )
            )
            connection.execute(
                text(
                    """
                    INSERT INTO commits_new (
                        id,
                        contract_id,
                        time_minutes,
                        done,
                        next_step,
                        happy_moment,
                        is_public,
                        source_ref,
                        created_at
                    )
                    SELECT
                        id,
                        contract_id,
                        time_minutes,
                        done,
                        next_step,
                        COALESCE(
                            happy_moment,
                            CASE
                                WHEN is_happy_moment = 1 THEN 'happy'
                                ELSE NULL
                            END
                        ) AS happy_moment,
                        is_public,
                        source_ref,
                        created_at
                    FROM commits
                    """
                )
            )
            connection.execute(text("DROP TABLE commits"))
            connection.execute(text("ALTER TABLE commits_new RENAME TO commits"))
