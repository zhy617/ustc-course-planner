---
name: product-ui-craft
description: >-
  Enforces product-level generalizability (zero hardcoding), pre-coding Grill-Me
  alignment, and Linear/Notion-grade frontend UI/UX craft (synthesizing Anthropic
  frontend-design and UI/UX Pro Max principles) for ustc-course-planner. Activate
  before designing, modifying, or reviewing any UI view, user workflow, seed/onboarding
  state, or cross-major feature.
---

# Product Generalizability, Grill-Me & Frontend UI Craft

Use this skill whenever designing, building, or reviewing UI pages, interaction
flows, onboarding/default states, or data-driven features in `ustc-course-planner`.

## Phase 1: Pre-Flight Grill-Me Gate (Before Writing Code)

Before touching templates, CSS, JS, or route handlers, run a short self-audit
(or recommend `/grill-me` when product decisions are open):

1. **Zero-Preset First-Run Journey**: Opening `/` for the first time lands on a
   clean, blank personal workspace (`选课工作台`, `rule_template_id = None` "暂不绑定培养方案 · 纯排课模式").
   Users can immediately search/add courses (with live total credits) or bind any
   community rule template / custom JSON at any time.
2. **Generalizability Stress Test**: Ask: *"If a Physics undergrad, a CS master,
   a Management PhD, and an AI student all open this page tomorrow, does
   anything break or feel tailored to the wrong person?"* If yes, redesign.
3. **Direct Manipulation Check**: Every core action (add/drop course, mark
   completed, filter courses, tweak credit thresholds, add busy slot, invite
   friend, toggle friend overlay) must happen in **1–2 clicks right where the
   user is looking**, never via hidden forms or manual ID entry.

## Phase 2: Zero-Hardcoding & Consistency Contract

Strictly forbid leaking specific examples into production UI or app logic:

1. **No Hardcoded Majors, Colleges, or Scenarios**:
   - Never hardcode specific major names, codes (e.g., `085410`, `085411`),
     plan titles (e.g., `"AI × 大数据"`), or nicknames (e.g., `"我和同学"`) in
     routes, templates, JS, or default workspace creation.
   - All rule templates, semesters, departments, courses, and member profiles
     must be loaded dynamically from PostgreSQL.
   - Adding or switching a major must require **only** a Model 1 JSON file (or
     inline personal `rule_overrides`), never code changes.
2. **Demo Data Isolation**:
   - Automated test fixtures (`demo_seed.py`) exist only for `pytest` or an
     explicit opt-in sample action—never as the user's default live workspace.
3. **Single Source of Truth**:
   - Display labels, credit buckets, departments, and eligibility rules come
     from Model 1–5 schemas and PostgreSQL queries.

## Phase 3: Linear / Notion Minimal Design System

Synthesizes Anthropic's `frontend-design` workflow and `ui-ux-pro-max`
system discipline to eliminate generic "AI slop":

1. **Design Tokens (`app/static/css/style.css`)**:
   - **Canvas & Surfaces**:
     - `--bg-canvas: #F9FAFB` (calm neutral page ground)
     - `--bg-surface: #FFFFFF` (cards, timetable, controls)
     - `--bg-subtle: #F3F4F6` (secondary pills, hover surfaces, muted headers)
     - `--border-hairline: #E5E7EB` (crisp 1px structural dividers)
     - `--border-strong: #D1D5DB` (interactive input borders)
   - **Typography & Contrast (WCAG AA >= 4.5:1)**:
     - `--text-primary: #111827`
     - `--text-secondary: #4B5563`
     - `--text-muted: #6B7280`
     - Tabular numerals (`font-variant-numeric: tabular-nums`) for periods, credits, and scores.
   - **Single Restrained Brand Accent**:
     - `--accent: #1D4ED8` (USTC Academic Blue), `--accent-hover: #1E40AF`, `--accent-soft: #EFF6FF`
   - **Deterministic Soft Morandi Course Palette (8 hues)**:
     - Each selected course on the timetable receives a stable hash-mapped soft
       Morandi tint (low-saturation fill + readable deep ink + crisp left accent
       border): Slate Blue, Sage Green, Warm Sand, Dusty Rose, Muted Lavender,
       Teal Mist, Apricot Cream, Steel Indigo.
   - **Elevation & Radius**:
     - Prefer `1px` hairlines over heavy drop shadows; use subtle shadow only
       for modals/popovers. Consistent radii: `6px` (buttons/inputs), `8px`
       (cards/blocks), `12px` (modals).

2. **Information Hierarchy & Progressive Disclosure**:
   - **Canvas First**: Weekly 13-period timetable is the visual anchor, showing
     ONLY selected courses and personal busy slots by default.
   - **Smart Discovery Bar**: Search input + lightweight filter chips (`开课学院`,
     `全部 / 研 / 本`, `仅看无冲突`, `仅看补缺口`) + paginated "加载更多" so
     2,800+ real sections stay fast and browsable.
   - **Inline Rule Customization**: In `学分进度`, when unbound, show clean
     total-credit summary + prompt to optionally pick a template; when bound,
     allow inline editing of `min_credits` / `max_credits` per rule (saved to
     `plan_members.rule_overrides`).
   - **Non-Intrusive Friend Collaboration**:
     - Solo mode: zero friend UI noise beyond `+ 添加好友`.
     - Multi-member mode: minimal member switcher pills in header + an optional
       `叠加好友时段` toggle that overlays friends' occupied slots as subtle
       translucent diagonal-hatched blocks on the timetable, plus unobtrusive
       `共同无冲突` / `好友冲突` pills on course cards.

## Phase 4: Multi-Pass Verification & Polish Checklist

Before declaring any UI change complete, run at least **two visual polish passes**:

1. **Zero-Hardcoding Grep**: Confirm no user-specific major/scenario strings
   exist in `app/templates/`, `app/static/`, or `app/views.py`.
2. **Automated Tests**: Run `pytest -v` (100% pass).
3. **Live Browser Audit (Pass 1 & Pass 2)**:
   - Inspect empty blank state, filtered search state, Morandi timetable state,
     credit override state, and friend-overlay state in a real browser.
   - Check console errors (must be 0), alignment, text truncation, contrast,
     and polish any visual roughness before reporting done.
