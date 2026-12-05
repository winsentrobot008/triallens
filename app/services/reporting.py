"""Assemble, render and export the TrialLens report."""

from __future__ import annotations

import html
import json
import re
from typing import Any

from ..personas import Persona

SCHEMA = "triallens.report/1"


def _persona_public(persona: Persona, language: str) -> dict[str, str]:
    return {
        "id": persona.id,
        "name": persona.name_zh if language == "zh" else persona.name_en,
        "tagline": persona.tagline_zh if language == "zh" else persona.tagline_en,
    }


def _page_metrics(facts: dict[str, Any]) -> dict[str, Any]:
    pages = facts.get("pages") or []
    if not pages:
        return {"pages": 0}
    entry = pages[0]
    timing = entry.get("timing") or {}
    layout = entry.get("layout") or {}
    return {
        "pages": len(pages),
        "entry_load_ms": timing.get("loadMs"),
        "entry_lcp_ms": timing.get("lcpMs"),
        "entry_cls": timing.get("cls"),
        "entry_overflow_px": layout.get("horizontalOverflowPx"),
        "entry_small_targets": len(layout.get("smallTargets") or []),
        "entry_images_without_alt": (entry.get("visual") or {}).get("imagesWithoutAlt"),
    }


def assemble_report(
    *,
    report_id: str,
    created_at: str,
    target_url: str,
    persona: Persona,
    language: str,
    mode: str,
    narrative: dict[str, Any],
    facts: dict[str, Any],
    usage: dict[str, Any],
) -> dict[str, Any]:
    return {
        "schema": SCHEMA,
        "id": report_id,
        "createdAt": created_at,
        "targetUrl": target_url,
        "mode": mode,
        "language": language,
        "persona": _persona_public(persona, language),
        "score": narrative["score"],
        "verdict": narrative["verdict"],
        "degraded": bool(facts.get("degraded")),
        "degradeReason": facts.get("degradeReason") or "",
        "firstImpression": narrative["first_impression"],
        "journey": narrative["journey"],
        "churnPoints": narrative.get("churn_points") or [],
        "retentionMoments": narrative.get("retention_moments") or [],
        "visualFindings": narrative["visual_findings"],
        "top3": narrative["top3"],
        "closingQuote": narrative.get("closing_quote", ""),
        "screenshots": facts.get("screenshots") or [],
        "timeline": facts.get("timeline") or [],
        "blockers": facts.get("blockers") or [],
        "metrics": _page_metrics(facts),
        "technical": {
            "pages": [
                {
                    "path": page.get("path"),
                    "title": page.get("title"),
                    "status": page.get("status"),
                    "timing": page.get("timing"),
                    "layout": page.get("layout"),
                }
                for page in (facts.get("pages") or [])[:8]
            ],
            "usage": usage,
        },
    }


def _replay_frames(report: dict[str, Any]) -> list[dict[str, Any]]:
    frames: list[dict[str, Any]] = []
    shots = report.get("screenshots") or []
    timeline = report.get("timeline") or []
    journey = report.get("journey") or []
    churn_points = report.get("churnPoints") or []
    elapsed = 0.0
    previous_at: float | None = None
    shot_total = max(1, len(shots))
    for index, shot in enumerate(shots):
        if not isinstance(shot, dict):
            continue
        file_name = str(shot.get("file") or "")
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", file_name):
            continue
        event = timeline[index] if index < len(timeline) and isinstance(timeline[index], dict) else {}
        step = journey[index] if index < len(journey) and isinstance(journey[index], dict) else {}
        try:
            wait = float(step.get("wait_seconds") or event.get("waitSeconds") or 0)
        except (TypeError, ValueError):
            wait = 0.0
        elapsed += max(0.0, wait)
        raw_at = event.get("atSeconds")
        try:
            at_seconds = float(raw_at) if raw_at is not None else round(elapsed, 1)
        except (TypeError, ValueError):
            at_seconds = round(elapsed, 1)
        if previous_at is not None and at_seconds <= previous_at:
            at_seconds = round(previous_at + max(wait, 0.5), 1)
        previous_at = at_seconds
        step_name = str(step.get("step") or event.get("action") or "")
        related = []
        churn_dicts = [item for item in churn_points if isinstance(item, dict)]

        def churn_matches(item: dict[str, Any]) -> bool:
            label = str(item.get("step") or "").strip()
            if not label or not step_name:
                return False
            if label == step_name or label in step_name or step_name in label:
                return True
            return len(label) >= 2 and len(step_name) >= 2 and label[:2] == step_name[:2]

        if step_name:
            related = [item for item in churn_dicts if churn_matches(item)]
        if not related and churn_dicts:
            position = min(len(churn_dicts) - 1, round(index * len(churn_dicts) / shot_total))
            related = [churn_dicts[position]]
        related = [
            {
                "moment": str(item.get("moment") or ""),
                "why": str(item.get("why_it_almost_lost_me") or ""),
                "severity": str(item.get("severity") or "medium"),
            }
            for item in related[:3]
        ]
        frames.append(
            {
                "src": f"/media/{report.get('id', '')}/{file_name}",
                "label": str(shot.get("label") or ""),
                "caption": str(shot.get("caption") or shot.get("label") or ""),
                "atSeconds": at_seconds,
                "action": str(event.get("action") or ""),
                "detail": str(step.get("detail") or event.get("detail") or ""),
                "step": step_name,
                "stepIndex": index + 1 if step else None,
                "feeling": str(step.get("feeling") or ""),
                "churn": related[:3],
            }
        )
    return frames


def _render_replay_section(report: dict[str, Any], *, zh: bool, is_owner: bool) -> str:
    frames = _replay_frames(report)
    if not frames:
        return ""
    payload = json.dumps(frames, ensure_ascii=False).replace("</", "<\\/")
    labels = {
        "title": "关键帧回放" if zh else "Keyframe replay",
        "hint": (
            "按步骤或时间戳跳转，逐帧查看当时的画面与评注；所有画面均来自本次报告已有截图。"
            if zh
            else "Jump by step or timestamp and review the screenshot and notes for that moment. Every frame comes from this report's existing screenshots."
        ),
        "prev": "上一帧" if zh else "Previous",
        "next": "下一帧" if zh else "Next",
        "play": "播放" if zh else "Play",
        "pause": "暂停" if zh else "Pause",
        "speed": "倍速" if zh else "Speed",
        "ask": "就这一帧追问体验官" if zh else "Ask about this frame",
        "missing": "这一帧的截图不可用，已保留步骤与评注。" if zh else "This frame's screenshot is unavailable; the step and notes are preserved.",
        "track": "关键帧时间轴" if zh else "Keyframe timeline",
        "noscript": "启用 JavaScript 后可播放关键帧时间轴。" if zh else "Enable JavaScript to play the keyframe timeline.",
    }
    speed_options = "".join(
        f'<option value="{value}"{" selected" if value == "1" else ""}>{value}×</option>'
        for value in ("0.5", "1", "1.5", "2")
    )
    first = frames[0]
    ask_button = (
        f'<button type="button" class="button secondary" id="replay-ask" hidden>{labels["ask"]}</button>'
        if is_owner
        else ""
    )
    return f"""
    <section class="report-section replay" id="keyframe-replay" aria-labelledby="replay-title">
      <h2 id="replay-title">{labels['title']}</h2>
      <p class="hint">{labels['hint']}</p>
      <div class="replay-stage">
        <figure class="replay-frame">
          <img id="replay-image" src="{_esc(first['src'])}" alt="{_esc(first['caption'])}"
               width="1280" height="800" loading="lazy" decoding="async">
          <p class="replay-missing" id="replay-missing" hidden>{labels['missing']}</p>
          <figcaption>
            <span id="replay-counter">1 / {len(frames)}</span> ·
            <span id="replay-time">{first['atSeconds']:.1f}s</span> ·
            <span id="replay-caption">{_esc(first['caption'])}</span>
          </figcaption>
        </figure>
        <div class="replay-notes">
          <h3 id="replay-step">{_esc(first['step'])}</h3>
          <p id="replay-detail">{_esc(first['detail'] or first['action'])}</p>
          <ul id="replay-churn" class="findings signals" hidden></ul>
          {ask_button}
        </div>
      </div>
      <div class="replay-controls">
        <button type="button" class="button secondary" id="replay-prev">{labels['prev']}</button>
        <button type="button" class="button primary" id="replay-play" aria-pressed="false">{labels['play']}</button>
        <button type="button" class="button secondary" id="replay-next">{labels['next']}</button>
        <label class="replay-speed">{labels['speed']}
          <select id="replay-speed">{speed_options}</select>
        </label>
        <progress id="replay-progress" value="1" max="{len(frames)}" aria-label="{'关键帧进度' if zh else 'Keyframe progress'}">1 / {len(frames)}</progress>
      </div>
      <ol id="replay-track" class="replay-track" aria-label="{labels['track']}"></ol>
      <p class="hint" id="replay-status" role="status" aria-live="polite"></p>
      <noscript><p class="hint">{labels['noscript']}</p></noscript>
      <script type="application/json" id="replay-data">{payload}</script>
    </section>
    """


def render_markdown(report: dict[str, Any], base_url: str = "") -> str:
    if report.get("audits"):
        from .joint_reporting import render_joint_markdown

        return render_joint_markdown(report, base_url)
    target = report.get("targetUrl") or ""
    zh = report.get("language") == "zh"
    base = base_url.rstrip("/")
    labels = {
        "score": "评分" if zh else "Score",
        "site": "网站" if zh else "Website",
        "reviewer": "体验官" if zh else "Reviewer",
        "date": "日期" if zh else "Date",
        "first": "第一眼印象" if zh else "First impression",
        "walk": "实操动线与卡点" if zh else "The walkthrough",
        "churn": "潜在流失点" if zh else "Where I almost left",
        "retention": "留存转折点" if zh else "Why I stayed",
        "visual": "视觉与细节挑刺" if zh else "Visual and detail notes",
        "top3": "最值得优先改动的 Top 3" if zh else "Top 3 changes worth making first",
        "quote": "用一句话总结" if zh else "In one sentence",
        "metrics": "支撑数据" if zh else "Supporting measurements",
        "waited": "等待" if zh else "waited",
        "effect": "预期效果" if zh else "Expected effect",
        "pages": "评审页面数" if zh else "Pages reviewed",
        "load": "首屏加载" if zh else "Entry load",
        "overflow": "横向溢出" if zh else "Horizontal overflow",
        "small": "过小点击目标" if zh else "Small tap targets",
    }
    feelings = (
        {"smooth": "顺畅", "hesitated": "犹豫", "stuck": "卡住"} if zh else {}
    )
    lines = [
        f"# {report['verdict']}",
        "",
        f"**{labels['score']}:** {report['score']}/100  ",
        f"**{labels['site']}:** {target}  ",
        f"**{labels['reviewer']}:** {report['persona']['name']} — {report['persona']['tagline']}  ",
        f"**{labels['date']}:** {report['createdAt']}",
        "",
    ]
    if report.get("degraded"):
        lines += [
            "> " + (
                "结构降级报告：浏览器无法完整渲染目标站点，本次仅基于服务端 HTML 检查可访问性与结构。本次试用未扣除额度。"
                if zh
                else "Structure-only report: the browser could not fully render the target, so only accessibility and structure checks from the served HTML were performed. This trial was not charged."
            ),
            "",
        ]
    lines += [
        f"## {labels['first']}",
        "",
        report["firstImpression"],
        "",
    ]
    for shot in report.get("screenshots") or []:
        src = f"{base}/media/{report['id']}/{shot['file']}" if base else f"/media/{report['id']}/{shot['file']}"
        lines += [f"![{shot.get('caption') or shot.get('label')}]({src})", ""]
    lines += [f"## {labels['walk']}", ""]
    for index, step in enumerate(report["journey"], start=1):
        wait = step.get("wait_seconds") or 0
        feeling = feelings.get(step["feeling"], step["feeling"])
        lines.append(
            f"{index}. **{step['step']}** — {step['detail']} "
            f"_（{labels['waited']} {wait:.1f}s, {feeling}）_" if zh else
            f"{index}. **{step['step']}** — {step['detail']} "
            f"_({labels['waited']} {wait:.1f}s, {feeling})_"
        )
    if report.get("churnPoints"):
        lines += ["", f"## {labels['churn']}", ""]
        for item in report["churnPoints"]:
            lines.append(f"- **{item.get('step') or '—'}** — {item.get('moment')} _{item.get('why_it_almost_lost_me')}_")
    if report.get("retentionMoments"):
        lines += ["", f"## {labels['retention']}", ""]
        for item in report["retentionMoments"]:
            lines.append(f"- **{item.get('moment')}** — {item.get('why_i_stayed')}")
    lines += ["", f"## {labels['visual']}", ""]
    for item in report["visualFindings"]:
        lines.append(f"- **{item['issue']}** — {item['impact']}")
    lines += ["", f"## {labels['top3']}", ""]
    for index, item in enumerate(report["top3"], start=1):
        lines.append(f"### {index}. {item['title']}")
        lines.append("")
        lines.append(f"{item['why']}")
        lines.append("")
        lines.append(f"_{labels['effect']}: {item['expected_effect']}_")
        lines.append("")
    if report.get("closingQuote"):
        lines += [f"## {labels['quote']}", "", f"> {report['closingQuote']}", ""]
    metrics = report.get("metrics") or {}
    if metrics:
        lines += [
            f"## {labels['metrics']}",
            "",
            f"- {labels['pages']}: {metrics.get('pages', 0)}",
            f"- {labels['load']}: {metrics.get('entry_load_ms', '-')} ms",
            f"- LCP: {metrics.get('entry_lcp_ms', '-')} ms",
            f"- CLS: {metrics.get('entry_cls', '-')}",
            f"- {labels['overflow']}: {metrics.get('entry_overflow_px', '-')} px",
            f"- {labels['small']}: {metrics.get('entry_small_targets', '-')}",
            "",
        ]
    return "\n".join(lines)


def _esc(value: Any) -> str:
    return html.escape(str(value or ""), quote=True)


CSS_VERSION = "20261205q"


def render_report_html(
    report: dict[str, Any],
    *,
    is_owner: bool,
    share_enabled: bool,
    share_url: str,
) -> str:
    if report.get("audits"):
        from .joint_reporting import render_joint_report_html

        return render_joint_report_html(
            report,
            is_owner=is_owner,
            share_enabled=share_enabled,
            share_url=share_url,
        )
    language = report.get("language", "en")
    zh = language == "zh"
    labels = {
        "score": "综合体验评分" if zh else "Overall experience",
        "first": "第一眼印象" if zh else "First impression",
        "walk": "实操动线与卡点" if zh else "The walkthrough",
        "churn": "潜在流失点" if zh else "Where I almost left",
        "retention": "留存转折点" if zh else "Why I stayed",
        "visual": "视觉与细节挑刺" if zh else "Visual and detail notes",
        "top3": "最值得优先改动的 Top 3" if zh else "Top 3 changes worth making first",
        "quote": "用一句话总结" if zh else "In one sentence",
        "metrics": "支撑数据（折叠）" if zh else "Supporting measurements",
        "share": "复制公开只读链接" if zh else "Copy public read-only link",
        "shared": "已开启公开只读链接" if zh else "Public read-only link is on",
        "delete": "删除这份报告" if zh else "Delete this report",
        "export": "导出 Markdown" if zh else "Export Markdown",
        "print": "打印 / 存为 PDF" if zh else "Print / Save as PDF",
        "home": "TrialLens 首页" if zh else "TrialLens home",
        "new": "生成你自己的试用报告" if zh else "Create your own trial report",
        "owner_only": "只有创建者可以管理这份报告。" if zh else "Only the creator can manage this report.",
    }
    score = int(report.get("score") or 0)
    shots = report.get("screenshots") or []
    hero = shots[0] if shots else None
    replay_section = _render_replay_section(report, zh=zh, is_owner=is_owner)

    def shot_figure(shot: dict[str, Any], class_name: str = "") -> str:
        return (
            f'<figure class="{class_name}">'
            f'<img src="/media/{_esc(report["id"])}/{_esc(shot.get("file"))}" '
            f'alt="{_esc(shot.get("caption") or shot.get("label"))}" decoding="async">'
            f'<figcaption>{_esc(shot.get("caption") or shot.get("label"))}</figcaption>'
            "</figure>"
        )

    journey_items = []
    for step in report.get("journey") or []:
        feeling = step.get("feeling", "hesitated")
        wait = float(step.get("wait_seconds") or 0)
        journey_items.append(
            f'<li class="feeling-{_esc(feeling)}">'
            f'<div class="step-head"><strong>{_esc(step.get("step"))}</strong>'
            f'<span class="wait">{wait:.1f}s</span></div>'
            f'<p>{_esc(step.get("detail"))}</p>'
            f'<span class="badge">{_esc(feeling)}</span>'
            "</li>"
        )
    churn_items = "".join(
        f'<li class="severity-{_esc(item.get("severity", "medium"))}">'
        f'<strong>{_esc(item.get("step") or "—")}</strong>'
        f'<p>{_esc(item.get("moment"))}</p>'
        f'<p class="signal-why">{_esc(item.get("why_it_almost_lost_me"))}</p></li>'
        for item in report.get("churnPoints") or []
    )
    retention_items = "".join(
        f'<li><strong>{_esc(item.get("moment"))}</strong>'
        f'<p>{_esc(item.get("why_i_stayed"))}</p></li>'
        for item in report.get("retentionMoments") or []
    )
    visual_items = "".join(
        f"<li><strong>{_esc(item.get('issue'))}</strong><p>{_esc(item.get('impact'))}</p></li>"
        for item in report.get("visualFindings") or []
    )
    top3_items = "".join(
        f'<li><span class="rank">{index}</span><div><h3>{_esc(item.get("title"))}</h3>'
        f'<p>{_esc(item.get("why"))}</p>'
        f'<p class="effect">{_esc(item.get("expected_effect"))}</p></div></li>'
        for index, item in enumerate(report.get("top3") or [], start=1)
    )
    detail_shots = "".join(shot_figure(shot) for shot in shots[1:4])
    metrics = report.get("metrics") or {}
    metric_rows = "".join(
        f"<tr><th scope=\"row\">{_esc(key)}</th><td>{_esc(value)}</td></tr>"
        for key, value in metrics.items()
    )

    ask_panel = ""
    if is_owner:
        from .joint_reporting import render_ask_panel

        ask_panel = render_ask_panel(report, zh)

    actions = ""
    if is_owner:
        actions = f"""
        <section class="report-actions" aria-label="Report actions">
          <button type="button" id="share-report" class="button secondary"
                  data-report-id="{_esc(report['id'])}" data-share-enabled="{1 if share_enabled else 0}">
            {labels['share']}
          </button>
          <a class="button secondary" href="/r/{_esc(report['id'])}.md">{labels['export']}</a>
          <button type="button" id="print-report" class="button secondary">{labels['print']}</button>
          <button type="button" id="delete-report" class="button danger"
                  data-report-id="{_esc(report['id'])}">{labels['delete']}</button>
          <p id="share-status" class="hint" role="status" aria-live="polite"></p>
        </section>
        <dialog id="delete-dialog" aria-labelledby="delete-title">
          <h2 id="delete-title">{labels['delete']}</h2>
          <p>{"删除后截图与报告不可恢复。" if zh else "The screenshots and report cannot be recovered after deletion."}</p>
          <form method="dialog">
            <button value="cancel" autofocus class="button secondary">{"取消" if zh else "Cancel"}</button>
            <button value="delete" class="button danger">{"确认删除" if zh else "Delete"}</button>
          </form>
        </dialog>
        <script src="/static/report.js?v={CSS_VERSION}" defer></script>
        """
    else:
        actions = ""

    degraded_note = ""
    if report.get("degraded"):
        message = (
            "结构降级报告：浏览器无法完整渲染目标站点，本次仅基于服务端 HTML 检查可访问性与结构。本次试用未扣除额度。"
            if zh
            else "Structure-only report: the browser could not fully render the target, so only accessibility and structure checks from the served HTML were performed. This trial was not charged."
        )
        degraded_note = (
            '<p style="margin:18px 0;padding:12px 16px;border-radius:14px;'
            'background:#fff4e5;border:1px solid #f0c36d;color:#6b4a12;font-weight:600;">'
            f"{_esc(message)}</p>"
        )

    return f"""<!doctype html>
<html lang="{'zh-CN' if zh else 'en'}">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{_esc(report['verdict'])} · TrialLens</title>
  <meta name="robots" content="noindex">
  <link rel="icon" href="/static/favicon.svg" type="image/svg+xml">
  <link rel="stylesheet" href="/static/report.css?v={CSS_VERSION}">
  <link rel="stylesheet" href="/static/report-timeline.css?v={CSS_VERSION}">
</head>
<body>
  <a class="skip-link" href="#report">Skip to report</a>
  <header class="site-header">
    <a class="brand" href="/"><span class="lens" aria-hidden="true"></span> TrialLens</a>
    <nav aria-label="Report">
      <a href="/">{labels['home']}</a>
      <a href="https://008ai.online">{'008AI 主页' if zh else '008AI Home'}</a>
    </nav>
  </header>
  <main id="report" class="report">
    <section class="report-hero">
      <div class="score" style="--score:{score}">
        <strong>{score}</strong><span>/100</span>
      </div>
      <div>
        <p class="eyebrow">{_esc(report['persona']['name'])} · {_esc(report['persona']['tagline'])}</p>
        <h1>{_esc(report['verdict'])}</h1>
        <p class="meta">{_esc(report['targetUrl'])} · {_esc(report['createdAt'][:10])}</p>
        {actions if is_owner else ''}
      </div>
    </section>
    {degraded_note}
    {shot_figure(hero, 'hero-shot') if hero else ''}
    <section class="report-section">
      <h2>{labels['first']}</h2>
      <p class="lede">{_esc(report['firstImpression'])}</p>
    </section>
    <section class="report-section">
      <h2>{labels['walk']}</h2>
      <ol class="journey">{''.join(journey_items)}</ol>
      <div class="shot-grid">{detail_shots}</div>
    </section>
    {replay_section}
    {f'<section class="report-section"><h2>{labels["churn"]}</h2><ul class="findings signals">{churn_items}</ul></section>' if churn_items else ''}
    {f'<section class="report-section"><h2>{labels["retention"]}</h2><ul class="findings signals retention">{retention_items}</ul></section>' if retention_items else ''}
    <section class="report-section">
      <h2>{labels['visual']}</h2>
      <ul class="findings">{visual_items}</ul>
    </section>
    <section class="report-section">
      <h2>{labels['top3']}</h2>
      <ol class="top3">{top3_items}</ol>
    </section>
    <section class="report-section quote">
      <h2>{labels['quote']}</h2>
      <blockquote>{_esc(report['closingQuote'])}</blockquote>
    </section>
    <details class="report-section measurements">
      <summary>{labels['metrics']}</summary>
      <table><tbody>{metric_rows}</tbody></table>
    </details>
    {ask_panel}
    <section class="report-cta">
      <a class="button primary" href="/">{labels['new']}</a>
    </section>
    {'' if is_owner else actions}
  </main>
  <footer class="site-footer">
    <p>© 2026 TrialLens · <a href="https://008ai.online">{'返回 008AI' if zh else 'Back to 008AI'}</a> · <a href="/privacy">Privacy</a> · <a href="/terms">Terms</a> · <a href="/refund">Refund</a> · <button type="button" class="link-button" id="feedback-open">{'反馈' if zh else 'Feedback'}</button></p>
    <noscript><a href="mailto:hello@008ai.online?subject=TrialLens%20feedback">{'邮件反馈' if zh else 'Feedback by email'}</a></noscript>
  </footer>

  <dialog id="feedback-dialog" aria-labelledby="feedback-title" aria-describedby="feedback-intro">
    <form id="feedback-form" method="dialog" novalidate>
      <h2 id="feedback-title">What got in your way?</h2>
      <p class="hint" id="feedback-intro">One sentence is enough. We read every note; nothing is published.</p>

      <div class="field">
        <label for="feedback-message" id="feedback-message-label">Your one-line blocker</label>
        <textarea id="feedback-message" name="message" rows="4" maxlength="2000"
          required autofocus aria-describedby="feedback-message-hint feedback-error"
          placeholder="e.g. I waited 6 seconds, hit 403, and could not find the price."></textarea>
        <p class="hint" id="feedback-message-hint">5–500 characters. No passwords, card numbers or private data.</p>
      </div>

      <div class="field">
        <label for="feedback-context" id="feedback-context-label">Page or report</label>
        <input id="feedback-context" name="context" type="text" readonly>
        <p class="hint" id="feedback-context-hint">Added automatically so we can reproduce it.</p>
      </div>

      <div class="field">
        <label for="feedback-contact" id="feedback-contact-label">Contact (optional)</label>
        <input id="feedback-contact" name="contact" type="text" maxlength="200"
          autocomplete="email" inputmode="email"
          placeholder="Email or handle, only if you want a reply.">
      </div>

      <div class="hp" aria-hidden="true">
        <label for="feedback-website">Website</label>
        <input id="feedback-website" name="website" type="text" tabindex="-1" autocomplete="off">
      </div>

      <p class="field-error" id="feedback-error" role="alert" hidden></p>
      <p class="hint" id="feedback-status" role="status" aria-live="polite"></p>

      <div class="form-actions">
        <button type="button" class="button ghost" id="feedback-cancel">Cancel</button>
        <button type="submit" class="button primary" id="feedback-submit" disabled>Send note</button>
      </div>
    </form>
  </dialog>

  <script src="/static/report-timeline.js?v={CSS_VERSION}" defer></script>
  <script src="/static/feedback.js?v={CSS_VERSION}" defer></script>
</body>
</html>"""


def report_json(report: dict[str, Any]) -> str:
    return json.dumps(report, ensure_ascii=False, indent=2)
