"""Joint-audit report assembly and rendering (kept separate to avoid a circular import)."""

from __future__ import annotations

import html
from typing import Any

from .reporting import CSS_VERSION, SCHEMA, _page_metrics


def _esc(value: Any) -> str:
    return html.escape(str(value or ""), quote=True)


def assemble_joint_report(
    *,
    report_id: str,
    created_at: str,
    target_url: str,
    language: str,
    personas: list[dict[str, Any]],
    audits: list[dict[str, Any]],
    comparison: dict[str, Any],
    facts: dict[str, Any],
    usage: dict[str, Any],
    partial: bool,
    failed_personas: list[str],
) -> dict[str, Any]:
    scores = [int(audit.get("score") or 0) for audit in audits]
    average = round(sum(scores) / len(scores)) if scores else 0
    return {
        "schema": SCHEMA,
        "id": report_id,
        "createdAt": created_at,
        "targetUrl": target_url,
        "mode": "joint",
        "language": language,
        "persona": {
            "id": "joint",
            "name": "联合体验官" if language == "zh" else "Joint reviewers",
            "tagline": f"{len(audits)} 位体验官横向会诊" if language == "zh" else f"{len(audits)} reviewers compared",
        },
        "personas": personas,
        "score": average,
        "verdict": comparison["summary"],
        "firstImpression": comparison["summary"],
        "journey": [],
        "churnPoints": [],
        "retentionMoments": [],
        "visualFindings": [],
        "top3": comparison["top3"],
        "closingQuote": "",
        "audits": audits,
        "comparison": comparison,
        "partial": partial,
        "failedPersonas": failed_personas,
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


def render_joint_markdown(report: dict[str, Any], base_url: str = "") -> str:
    zh = report.get("language") == "zh"
    base = base_url.rstrip("/")
    comparison = report.get("comparison") or {}
    lines = [
        f"# {report.get('verdict', '')}",
        "",
        f"**{'评分' if zh else 'Score'}:** {report.get('score', 0)}/100  ",
        f"**{'网站' if zh else 'Website'}:** {report.get('targetUrl', '')}  ",
        f"**{'会诊' if zh else 'Joint audit'}:** {len(report.get('audits') or [])} {'位体验官' if zh else 'reviewers'}",
        "",
        f"## {'联合会诊总览' if zh else 'Joint overview'}",
        "",
        f"{comparison.get('summary', '')}",
        "",
        f"### {'共识痛点' if zh else 'Shared friction'}",
        "",
    ]
    for item in comparison.get("consensus") or []:
        lines.append(f"- **{item.get('title')}** — {item.get('detail')} ({', '.join(item.get('personas') or [])})")
    lines += ["", f"### {'视角分歧' if zh else 'Divergences'}", ""]
    for item in comparison.get("divergences") or []:
        lines.append(f"- **{item.get('topic')}** — {item.get('why_it_matters')}")
        for position in item.get("positions") or []:
            lines.append(f"  - {position.get('persona')}: {position.get('position')}")
    lines += ["", f"### {'跨角色 Top 3' if zh else 'Cross-persona Top 3'}", ""]
    for index, item in enumerate(comparison.get("top3") or [], start=1):
        lines.append(f"{index}. **{item.get('title')}** — {item.get('why')} _{item.get('expected_effect')}_")

    for audit in report.get("audits") or []:
        persona = audit.get("persona") or {}
        lines += [
            "",
            "---",
            "",
            f"## {persona.get('name', '')} — {audit.get('score', 0)}/100",
            "",
            audit.get("firstImpression", ""),
            "",
            f"### {'实操动线' if zh else 'Walkthrough'}",
            "",
        ]
        for index, step in enumerate(audit.get("journey") or [], start=1):
            lines.append(
                f"{index}. **{step.get('step')}** — {step.get('detail')} "
                f"_({float(step.get('wait_seconds') or 0):.1f}s, {step.get('feeling')})_"
            )
        if audit.get("churnPoints"):
            lines += ["", f"### {'潜在流失点' if zh else 'Where I almost left'}", ""]
            for item in audit["churnPoints"]:
                lines.append(
                    f"- **{item.get('step')}** — {item.get('moment')} _{item.get('why_it_almost_lost_me')}_"
                )
        if audit.get("retentionMoments"):
            lines += ["", f"### {'留存转折点' if zh else 'Why I stayed'}", ""]
            for item in audit["retentionMoments"]:
                lines.append(f"- **{item.get('moment')}** — {item.get('why_i_stayed')}")
        if audit.get("visualFindings"):
            lines += ["", f"### {'视觉与细节' if zh else 'Visual notes'}", ""]
            for item in audit["visualFindings"]:
                lines.append(f"- **{item.get('issue')}** — {item.get('impact')}")
        if audit.get("top3"):
            lines += ["", "### Top 3", ""]
            for index, item in enumerate(audit["top3"], start=1):
                lines.append(
                    f"{index}. **{item.get('title')}** — {item.get('why')} _{item.get('expected_effect')}_"
                )
        if audit.get("closingQuote"):
            lines += ["", f"> {audit['closingQuote']}"]

    shots = report.get("screenshots") or []
    if shots:
        lines += ["", f"## {'截图' if zh else 'Screenshots'}", ""]
        for shot in shots:
            src = f"{base}/media/{report['id']}/{shot['file']}" if base else f"/media/{report['id']}/{shot['file']}"
            lines += [f"![{shot.get('caption') or shot.get('label')}]({src})", ""]
    return "\n".join(lines)


def render_ask_panel(report: dict[str, Any], zh: bool) -> str:
    personas = []
    for audit in report.get("audits") or []:
        persona = audit.get("persona") or {}
        if persona.get("id"):
            personas.append(persona)
    if not personas:
        personas = [report.get("persona") or {}]
    select = ""
    if len(personas) > 1:
        options = "".join(
            f'<option value="{_esc(persona.get("id"))}">{_esc(persona.get("name"))}</option>'
            for persona in personas
        )
        select = (
            f'<div class="field"><label for="ask-persona">{"体验官" if zh else "Reviewer"}</label>'
            f'<select id="ask-persona">{options}</select></div>'
        )
    chips = [
        ("最大的流失卡点是什么？" if zh else "Where would you leave first?"),
        ("如果把价格放到首屏，你会下单吗？" if zh else "If the price were above the fold, would you buy?"),
        ("你会先改哪一件事？" if zh else "What would you fix first?"),
    ]
    chip_html = "".join(
        f'<button type="button" class="ask-chip" data-question="{_esc(question)}">{_esc(question)}</button>'
        for question in chips
    )
    return f"""
    <section class="ask-panel" id="ask-panel" data-report-id="{_esc(report['id'])}" data-language="{'zh' if zh else 'en'}" aria-labelledby="ask-title">
      <h2 id="ask-title">{"追问体验官" if zh else "Ask the reviewer"}</h2>
      <p class="hint">{"只基于这份报告回答；追问有轮次上限，失败不消耗轮次。" if zh else "Answers use only this report. Follow-ups are capped; a failed answer does not consume a round."}</p>
      <div class="ask-head">
        {select}
        <p class="hint" id="ask-remaining" role="status" aria-live="polite"></p>
      </div>
      <div id="ask-messages" class="ask-messages" aria-live="polite"></div>
      <div id="ask-chips" class="ask-chips">{chip_html}</div>
      <form id="ask-form" novalidate>
        <div class="field">
          <label for="ask-question">{"你的追问" if zh else "Your follow-up"}</label>
          <textarea id="ask-question" name="question" rows="2" maxlength="500" required aria-describedby="ask-hint"></textarea>
          <p class="hint" id="ask-hint">{"例如：为什么在第 2 步犹豫？如果改掉这个价格问题，你会下单吗？" if zh else "For example: why did you hesitate at step 2? If the price issue were fixed, would you buy?"}</p>
        </div>
        <p class="field-error" id="ask-error" role="alert" hidden></p>
        <div class="form-actions">
          <button type="submit" class="button primary" id="ask-submit">{"发送追问" if zh else "Send follow-up"}</button>
        </div>
      </form>
    </section>
    """


def _audit_panel(audit: dict[str, Any], persona_id: str, hidden: bool, labels: dict[str, str]) -> str:
    persona = audit.get("persona") or {}
    journey = "".join(
        f'<li class="feeling-{_esc(step.get("feeling", "hesitated"))}"><div class="step-head">'
        f'<strong>{_esc(step.get("step"))}</strong><span class="wait">{float(step.get("wait_seconds") or 0):.1f}s</span></div>'
        f'<p>{_esc(step.get("detail"))}</p><span class="badge">{_esc(step.get("feeling"))}</span></li>'
        for step in audit.get("journey") or []
    )
    churn = "".join(
        f'<li class="severity-{_esc(item.get("severity", "medium"))}"><strong>{_esc(item.get("step"))}</strong>'
        f'<p>{_esc(item.get("moment"))}</p><p class="signal-why">{_esc(item.get("why_it_almost_lost_me"))}</p></li>'
        for item in audit.get("churnPoints") or []
    )
    retention = "".join(
        f'<li><strong>{_esc(item.get("moment"))}</strong><p>{_esc(item.get("why_i_stayed"))}</p></li>'
        for item in audit.get("retentionMoments") or []
    )
    visuals = "".join(
        f'<li><strong>{_esc(item.get("issue"))}</strong><p>{_esc(item.get("impact"))}</p></li>'
        for item in audit.get("visualFindings") or []
    )
    top3 = "".join(
        f'<li><span class="rank">{index}</span><div><h3>{_esc(item.get("title"))}</h3>'
        f'<p>{_esc(item.get("why"))}</p><p class="effect">{_esc(item.get("expected_effect"))}</p></div></li>'
        for index, item in enumerate(audit.get("top3") or [], start=1)
    )
    return f'''
    <section class="audit-panel" data-audit="{_esc(persona_id)}" {'hidden' if hidden else ''}>
      <div class="audit-score"><strong>{int(audit.get("score") or 0)}</strong><span>/100</span>
        <p>{_esc(persona.get("name"))} · {_esc(persona.get("tagline"))}</p></div>
      <h2>{_esc(audit.get("verdict"))}</h2>
      <section class="report-section"><h3>{labels['first']}</h3><p class="lede">{_esc(audit.get("firstImpression"))}</p></section>
      <section class="report-section"><h3>{labels['walk']}</h3><ol class="journey">{journey}</ol></section>
      {f'<section class="report-section"><h3>{labels["churn"]}</h3><ul class="findings signals">{churn}</ul></section>' if churn else ''}
      {f'<section class="report-section"><h3>{labels["retention"]}</h3><ul class="findings signals retention">{retention}</ul></section>' if retention else ''}
      {f'<section class="report-section"><h3>{labels["visual"]}</h3><ul class="findings">{visuals}</ul></section>' if visuals else ''}
      <section class="report-section"><h3>Top 3</h3><ol class="top3">{top3}</ol></section>
      {f'<blockquote>{_esc(audit.get("closingQuote"))}</blockquote>' if audit.get("closingQuote") else ''}
    </section>'''


def render_joint_report_html(
    report: dict[str, Any],
    *,
    is_owner: bool,
    share_enabled: bool,
    share_url: str,
) -> str:
    zh = report.get("language") == "zh"
    labels = {
        "overview": "联合会诊总览" if zh else "Joint overview",
        "consensus": "共识痛点" if zh else "Shared friction",
        "divergences": "视角分歧" if zh else "Divergences",
        "top3": "跨角色 Top 3" if zh else "Cross-persona Top 3",
        "first": "第一眼印象" if zh else "First impression",
        "walk": "实操动线与卡点" if zh else "The walkthrough",
        "churn": "潜在流失点" if zh else "Where I almost left",
        "retention": "留存转折点" if zh else "Why I stayed",
        "visual": "视觉与细节挑刺" if zh else "Visual and detail notes",
        "share": "复制公开只读链接" if zh else "Copy public read-only link",
        "delete": "删除这份报告" if zh else "Delete this report",
        "export": "导出 Markdown" if zh else "Export Markdown",
        "print": "打印 / 存为 PDF" if zh else "Print / Save as PDF",
        "home": "TrialLens 首页" if zh else "TrialLens home",
        "new": "生成你自己的试用报告" if zh else "Create your own trial report",
    }
    comparison = report.get("comparison") or {}
    audits = report.get("audits") or []
    score = int(report.get("score") or 0)
    shots = report.get("screenshots") or []
    hero = shots[0] if shots else None

    def shot_figure(shot: dict[str, Any], class_name: str = "") -> str:
        return (
            f'<figure class="{class_name}"><img src="/media/{_esc(report["id"])}/{_esc(shot.get("file"))}" '
            f'alt="{_esc(shot.get("caption") or shot.get("label"))}" decoding="async">'
            f'<figcaption>{_esc(shot.get("caption") or shot.get("label"))}</figcaption></figure>'
        )

    tabs = (
        '<button type="button" class="audit-tab is-active" role="tab" aria-selected="true" data-audit="overview">'
        + labels["overview"]
        + "</button>"
    )
    for audit in audits:
        persona = audit.get("persona") or {}
        tabs += (
            f'<button type="button" class="audit-tab" role="tab" aria-selected="false" data-audit="{_esc(persona.get("id"))}">'
            f'{_esc(persona.get("name"))} · {int(audit.get("score") or 0)}</button>'
        )
    consensus = "".join(
        f'<li><strong>{_esc(item.get("title"))}</strong><p>{_esc(item.get("detail"))}</p>'
        f'<p class="signal-why">{_esc(", ".join(item.get("personas") or []))}</p></li>'
        for item in comparison.get("consensus") or []
    )
    divergences = "".join(
        f'<li><strong>{_esc(item.get("topic"))}</strong><p>{_esc(item.get("why_it_matters"))}</p>'
        + "".join(
            f'<p class="signal-why"><b>{_esc(position.get("persona"))}</b>: {_esc(position.get("position"))}</p>'
            for position in item.get("positions") or []
        )
        + "</li>"
        for item in comparison.get("divergences") or []
    )
    cross_top3 = "".join(
        f'<li><span class="rank">{index}</span><div><h3>{_esc(item.get("title"))}</h3>'
        f'<p>{_esc(item.get("why"))}</p><p class="effect">{_esc(item.get("expected_effect"))}</p></div></li>'
        for index, item in enumerate(comparison.get("top3") or [], start=1)
    )
    panels = "".join(
        _audit_panel(audit, (audit.get("persona") or {}).get("id", str(index)), index != 0, labels)
        for index, audit in enumerate(audits)
    )
    detail_shots = "".join(shot_figure(shot) for shot in shots[1:4])
    actions = f'''
    <section class="report-actions" aria-label="Report actions">
      <button type="button" id="share-report" class="button secondary" data-report-id="{_esc(report['id'])}">{labels['share']}</button>
      <a class="button secondary" href="/r/{_esc(report['id'])}.md">{labels['export']}</a>
      <button type="button" id="print-report" class="button secondary">{labels['print']}</button>
      <button type="button" id="delete-report" class="button danger" data-report-id="{_esc(report['id'])}">{labels['delete']}</button>
      <p id="share-status" class="hint" role="status" aria-live="polite"></p>
    </section>
    <dialog id="delete-dialog" aria-labelledby="delete-title">
      <h2 id="delete-title">{labels['delete']}</h2>
      <p>{"删除后报告与截图不可恢复。" if zh else "The report and screenshots cannot be recovered."}</p>
      <form method="dialog">
        <button value="cancel" autofocus class="button secondary">{"取消" if zh else "Cancel"}</button>
        <button value="delete" class="button danger">{"确认删除" if zh else "Delete"}</button>
      </form>
    </dialog>'''
    ask_panel = render_ask_panel(report, zh) if is_owner else ""
    partial = (
        '<p class="hint">部分角色未能完成评审，已保留成功角色的会诊结果。</p>'
        if zh
        else '<p class="hint">Some reviewers could not finish; successful audits are shown.</p>'
    ) if report.get("partial") else ""
    return f'''<!doctype html>
<html lang="{'zh-CN' if zh else 'en'}">
<head>
  <meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{_esc(report.get("verdict"))} · TrialLens</title>
  <meta name="robots" content="noindex">
  <link rel="icon" href="/static/favicon.svg" type="image/svg+xml">
  <link rel="stylesheet" href="/static/report.css?v={CSS_VERSION}">
</head>
<body>
  <a class="skip-link" href="#report">Skip to report</a>
  <header class="site-header"><a class="brand" href="/"><span class="lens" aria-hidden="true"></span> TrialLens</a>
    <nav aria-label="Report"><a href="/">{labels['home']}</a></nav></header>
  <main id="report" class="report">
    <section class="report-hero">
      <div class="score" style="--score:{score}"><strong>{score}</strong><span>/100</span></div>
      <div><p class="eyebrow">{_esc(report["persona"]["name"])} · {_esc(report["persona"]["tagline"])}</p>
        <h1>{_esc(report["verdict"])}</h1>
        <p class="meta">{_esc(report["targetUrl"])} · {_esc(report["createdAt"][:10])}</p>
        {actions if is_owner else ''}</div>
    </section>
    {partial}
    {shot_figure(hero, "hero-shot") if hero else ""}
    <nav class="audit-tabs" role="tablist" aria-label="Audits">{tabs}</nav>
    <section class="audit-panel" data-audit="overview">
      <h2>{labels['overview']}</h2>
      <p class="lede">{_esc(comparison.get("summary"))}</p>
      <h3>{labels['consensus']}</h3><ul class="findings signals">{consensus}</ul>
      <h3>{labels['divergences']}</h3><ul class="findings">{divergences}</ul>
      <h3>{labels['top3']}</h3><ol class="top3">{cross_top3}</ol>
      <div class="shot-grid">{detail_shots}</div>
    </section>
    {panels}
    {ask_panel}
    <section class="report-cta"><a class="button primary" href="/">{labels['new']}</a></section>
  </main>
  <footer class="site-footer"><p>© 2026 TrialLens · <a href="/privacy">Privacy</a> · <a href="/terms">Terms</a> · <a href="/refund">Refund</a></p></footer>
  <script src="/static/report.js?v={CSS_VERSION}" defer></script>
</body>
</html>'''
