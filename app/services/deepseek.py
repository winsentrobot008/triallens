"""DeepSeek (OpenAI-compatible) report writer.

The model receives structured observations only: page titles, visible text
excerpts, timings and layout facts. It never receives HTML, cookies, headers
or uploaded files. A failed or malformed response fails the job so the free
trial is refunded instead of returning a fabricated report.
"""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any

from ..config import Settings
from ..personas import Persona


class LlmError(RuntimeError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass
class Narrative:
    data: dict[str, Any]
    usage: dict[str, Any]


@dataclass
class FollowupAnswer:
    data: dict[str, Any]
    usage: dict[str, Any]


@dataclass
class JointNarrative:
    data: dict[str, Any]
    usage: dict[str, Any]
    fallback: bool = False


SYSTEM_PROMPT_EN = """You are a real first-time user writing a candid trial report for a website.
Write like a person who just used the product, not like a QA engineer.
Rules:
- Use plain, specific, friendly language. No API paths, stack traces, HTTP codes, CSS selectors or code jargon.
- Refer to what you saw and how long you waited. Quote short on-screen text when useful.
- Be honest but constructive; do not invent features, prices or pages that are not in the observations.
- Return JSON only, matching the requested schema exactly.
"""

SYSTEM_PROMPT_ZH = """你是一位真实的首次体验用户，正在写一份坦率、口语化的网站试用报告。
要像普通用户写体验复盘，不要像工程师写 QA 日志。
规则：
- 用大白话、具体、友好。禁止出现接口路径、堆栈、HTTP 状态码、CSS 选择器或代码黑话。
- 描述你实际看到的内容和等待时长，可以引用屏幕上的短文案。
- 诚实但有建设性；不要编造观察数据里没有的功能、价格或页面。
- 只返回 JSON，严格符合要求的字段结构。
"""

SCHEMA_HINT = {
    "score": "integer 0-100",
    "verdict": "one sentence, <= 180 chars, says whether you would stay or pay",
    "first_impression": "80-160 words about the first five seconds",
    "journey": [
        {
            "step": "short label of the step",
            "detail": "what happened in plain language",
            "wait_seconds": "number",
            "feeling": "smooth | hesitated | stuck",
        }
    ],
    "visual_findings": [
        {"issue": "what looked off", "impact": "why it hurts trust or conversion"}
    ],
    "churn_points": [
        {
            "step": "where I almost left or hesitated",
            "moment": "what happened in plain language",
            "why_it_almost_lost_me": "why this moment hurt",
            "severity": "high | medium | low"
        }
    ],
    "retention_moments": [
        {"moment": "what made me stay", "why_i_stayed": "the reason it worked"}
    ],
    "top3": [
        {
            "title": "specific change",
            "why": "why it matters",
            "expected_effect": "likely effect on trust or conversion",
        }
    ],
    "closing_quote": "one candid sentence a real user might say",
}


def _clean(value: Any, limit: int) -> str:
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", " ", str(value or ""))
    text = re.sub(r"\s+", " ", text).strip()
    return text[:limit]


def _as_float(value: Any) -> float:
    try:
        return round(float(value), 1)
    except (TypeError, ValueError):
        return 0.0


def _compact_facts(facts: dict[str, Any]) -> dict[str, Any]:
    pages = []
    for page in (facts.get("pages") or [])[:8]:
        pages.append(
            {
                "path": _clean(page.get("path"), 120),
                "title": _clean(page.get("title"), 160),
                "status": page.get("status"),
                "headings": [_clean(item, 120) for item in (page.get("headings") or [])[:3]],
                "text_excerpt": _clean(page.get("textExcerpt"), 700),
                "timing": page.get("timing") or {},
                "layout": page.get("layout") or {},
                "visual": page.get("visual") or {},
                "behavior": {
                    "dwell_seconds": _as_float(page.get("dwellSeconds")),
                    "first_action_delay_seconds": _as_float(page.get("firstActionDelaySeconds")),
                    "repeat_clicks": page.get("repeatClicks") or 0,
                    "backtracks": page.get("backtracks") or 0,
                },
                "detail": {
                    "duplicate_labels": (page.get("detail") or {}).get("duplicateLabels") or [],
                    "small_critical_text": (page.get("detail") or {}).get("smallCriticalText") or [],
                    "first_viewport_ctas": (page.get("detail") or {}).get("ctas") or {},
                    "limit_signals": (page.get("detail") or {}).get("limitSignals") or [],
                    "jargon_count": (page.get("detail") or {}).get("jargonCount") or 0,
                    "concrete_count": (page.get("detail") or {}).get("concreteCount") or 0,
                },
                "interactions": [
                    {
                        "target": _clean(item.get("target"), 100),
                        "wait_seconds": _as_float(item.get("waitSeconds")),
                        "note": _clean(item.get("note"), 120),
                    }
                    for item in (page.get("interactions") or [])[:4]
                ],
            }
        )
    timeline = []
    for event in (facts.get("timeline") or [])[:40]:
        timeline.append(
            {
                "at_seconds": _as_float(event.get("atSeconds")),
                "phase": _clean(event.get("phase"), 40),
                "action": _clean(event.get("action"), 120),
                "detail": _clean(event.get("detail"), 240),
                "wait_seconds": _as_float(event.get("waitSeconds")),
            }
        )
    return {
        "target": facts.get("target"),
        "mode": facts.get("mode", "url"),
        "pages": pages,
        "timeline": timeline,
        "persona_observations": facts.get("personaObservations") or [],
        "screenshots": [
            {"label": _clean(item.get("label"), 120), "caption": _clean(item.get("caption"), 160)}
            for item in (facts.get("screenshots") or [])[:8]
        ],
        "blockers": facts.get("blockers") or [],
        "vision_observations": facts.get("visionObservations") or {},
        "signals": _compact_signals(facts.get("signals") or {}),
    }


def _compact_signals(signals: dict[str, Any]) -> dict[str, Any]:
    behavior = signals.get("behavior") or {}
    detail = signals.get("detail") or {}
    return {
        "page_dwell": (behavior.get("pageDwell") or [])[:8],
        "churn_candidates": (behavior.get("churnCandidates") or [])[:6],
        "retention_candidates": (behavior.get("retentionCandidates") or [])[:6],
        "duplicate_labels": (detail.get("duplicateLabels") or [])[:6],
        "small_critical_text": (detail.get("smallCriticalText") or [])[:6],
        "cta_summary": detail.get("ctaSummary") or {},
        "dry_wait": detail.get("dryWait") or {},
    }


def _build_user_prompt(
    *,
    target: str,
    persona: Persona,
    language: str,
    custom_goal: str,
    facts: dict[str, Any],
) -> str:
    persona_text = (
        f"{persona.name_zh}：{persona.description_zh}"
        if language == "zh"
        else f"{persona.name_en}: {persona.description_en}"
    )
    goal = custom_goal.strip()
    if language == "zh":
        instruction = (
            f"体验官人设：{persona_text}\n"
            f"测试目标：{'用户补充：' + goal if goal else '按人设自由体验'}\n"
            "请完全用简体中文写报告，语气像真实用户。只依据下面的观察数据。\n"
        )
    else:
        instruction = (
            f"Reviewer persona: {persona_text}\n"
            f"Extra goal: {goal if goal else 'none — review as the persona'}\n"
            "Write the entire report in English, in a real user's voice. Use only the observations below.\n"
        )
    return (
        instruction
        + f"Website: {target}\n"
        + "Observation data (JSON):\n"
        + json.dumps(_compact_facts(facts), ensure_ascii=False)
        + "\n\nRequired JSON schema:\n"
        + json.dumps(SCHEMA_HINT, ensure_ascii=False)
        + "\nReturn between 4 and 8 journey items and exactly 3 top3 items. "
        + "Add 1-3 churn_points (where the persona would hesitate or leave) and 1-3 "
        + "retention_moments (what kept them), using the signals and timeline. "
        + "If the signals contain no such moment, return empty arrays."
    )


def _extract_json(text: str) -> dict[str, Any]:
    text = text.strip()
    fenced = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, re.DOTALL)
    if fenced:
        text = fenced.group(1)
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        start = text.find("{")
        end = text.rfind("}")
        if start == -1 or end <= start:
            raise LlmError("LLM_BAD_OUTPUT", "The report model did not return JSON.")
        try:
            data = json.loads(text[start : end + 1])
        except json.JSONDecodeError as exc:
            raise LlmError("LLM_BAD_OUTPUT", "The report model returned invalid JSON.") from exc
    if not isinstance(data, dict):
        raise LlmError("LLM_BAD_OUTPUT", "The report model returned a non-object payload.")
    return data


CHURN_MOMENTS_ZH = {
    "slow_load": "在 {step} 等页面出现",
    "dry_wait": "在 {step} 干等内容出现",
    "slow_first_action": "在 {step} 找不到可点的下一步",
    "horizontal_overflow": "在 {step} 页面横向超出屏幕",
    "duplicate_labels": "在 {step} 看到重复按钮或文案",
    "tiny_text": "在 {step} 关键说明字太小",
    "repeat_click": "在 {step} 点了两次仍没反应",
    "backtrack": "在 {step} 退回上一页找信息",
    "mobile_targets": "在 {step} 按钮太小不好点",
    "no_clear_action": "在 {step} 首屏没有明确下一步",
    "no_pricing": "找不到清楚的价格",
    "no_trust": "找不到条款、退款或隐私证明",
    "concept_page": "页面更像概念页",
    "cta_clutter": "在 {step} 首屏按钮太多、都在抢注意力",
}


def _fallback_churn(candidate: dict[str, Any], language: str) -> dict[str, Any]:
    step = _clean(candidate.get("step") or candidate.get("path"), 120) or "page"
    code = str(candidate.get("code") or "")
    severity = candidate.get("severity") if candidate.get("severity") in {"high", "medium", "low"} else "medium"
    if language == "zh":
        moment = CHURN_MOMENTS_ZH.get(code, "在 {step} 我犹豫了").format(step=step)
        why = "这一步超过了我的人设耐心，或让我多犹豫了一次。"
    else:
        moment = _clean(candidate.get("reason"), 300) or f"I hesitated at {step}."
        why = "This step exceeded the persona's patience or added friction."
    return {"step": step, "moment": moment, "why_it_almost_lost_me": why, "severity": severity}


def _fallback_retention(candidate: dict[str, Any], language: str) -> dict[str, Any]:
    path = _clean(candidate.get("path"), 120)
    code = str(candidate.get("code") or "")
    zh = {
        "price_visible": "看到可读的价格信号",
        "trust_visible": "看到退款、条款或隐私证明",
        "fast_first_screen": "首屏很快出现",
        "clear_action": "看到明确的下一步",
    }.get(code, "找到一个让我愿意继续看的点")
    en = {
        "price_visible": "I found a readable price signal",
        "trust_visible": "I found trust material",
        "fast_first_screen": "The first screen appeared quickly",
        "clear_action": "I found a clear next action",
    }.get(code, "I found a reason to keep going")
    if language == "zh":
        return {"moment": f"{zh}（{path}）" if path else zh, "why_i_stayed": "这让我愿意继续看下去。"}
    return {"moment": f"{en} at {path}" if path else en, "why_i_stayed": "It gave me a reason to continue."}


def _validate(data: dict[str, Any], language: str, facts: dict[str, Any] | None = None) -> dict[str, Any]:
    score = data.get("score")
    try:
        score = int(round(float(score)))
    except (TypeError, ValueError):
        raise LlmError("LLM_BAD_OUTPUT", "The report score is missing or invalid.")
    score = max(0, min(100, score))

    verdict = _clean(data.get("verdict"), 240)
    first_impression = _clean(data.get("first_impression"), 1400)
    closing_quote = _clean(data.get("closing_quote"), 240)
    if not verdict or not first_impression:
        raise LlmError("LLM_BAD_OUTPUT", "The report is missing its verdict or first impression.")

    journey = []
    for item in data.get("journey") or []:
        if not isinstance(item, dict):
            continue
        step = _clean(item.get("step"), 100)
        detail = _clean(item.get("detail"), 500)
        if not step or not detail:
            continue
        feeling = item.get("feeling")
        if feeling not in {"smooth", "hesitated", "stuck"}:
            feeling = "hesitated"
        journey.append(
            {
                "step": step,
                "detail": detail,
                "wait_seconds": _as_float(item.get("wait_seconds")),
                "feeling": feeling,
            }
        )
    if len(journey) < 2:
        raise LlmError("LLM_BAD_OUTPUT", "The report journey is too short.")

    visuals = []
    for item in data.get("visual_findings") or []:
        if not isinstance(item, dict):
            continue
        issue = _clean(item.get("issue"), 240)
        impact = _clean(item.get("impact"), 300)
        if issue:
            visuals.append({"issue": issue, "impact": impact})

    top3 = []
    for item in data.get("top3") or []:
        if not isinstance(item, dict):
            continue
        title = _clean(item.get("title"), 160)
        why = _clean(item.get("why"), 300)
        effect = _clean(item.get("expected_effect"), 300)
        if title:
            top3.append({"title": title, "why": why, "expected_effect": effect})
    if len(top3) != 3:
        raise LlmError("LLM_BAD_OUTPUT", "The report must contain exactly three recommendations.")

    churn_points = []
    for item in data.get("churn_points") or []:
        if not isinstance(item, dict):
            continue
        moment = _clean(item.get("moment"), 300)
        step = _clean(item.get("step"), 120)
        why = _clean(item.get("why_it_almost_lost_me"), 300)
        severity = item.get("severity")
        if severity not in {"high", "medium", "low"}:
            severity = "medium"
        if moment:
            churn_points.append(
                {"step": step, "moment": moment, "why_it_almost_lost_me": why, "severity": severity}
            )
    if not churn_points and facts:
        for candidate in ((facts.get("signals") or {}).get("behavior") or {}).get("churnCandidates") or []:
            churn_points.append(_fallback_churn(candidate, language))
            if len(churn_points) >= 3:
                break

    retention_moments = []
    for item in data.get("retention_moments") or []:
        if not isinstance(item, dict):
            continue
        moment = _clean(item.get("moment"), 300)
        why = _clean(item.get("why_i_stayed"), 300)
        if moment:
            retention_moments.append({"moment": moment, "why_i_stayed": why})
    if not retention_moments and facts:
        for candidate in ((facts.get("signals") or {}).get("behavior") or {}).get("retentionCandidates") or []:
            retention_moments.append(_fallback_retention(candidate, language))
            if len(retention_moments) >= 3:
                break

    return {
        "score": score,
        "verdict": verdict,
        "first_impression": first_impression,
        "journey": journey[:10],
        "visual_findings": visuals[:8],
        "churn_points": churn_points[:5],
        "retention_moments": retention_moments[:5],
        "top3": top3,
        "closing_quote": closing_quote,
    }


class ReportWriter:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def write(
        self,
        *,
        target: str,
        persona: Persona,
        language: str,
        custom_goal: str,
        facts: dict[str, Any],
    ) -> Narrative:
        if not self.settings.llm_ready:
            raise LlmError("LLM_NOT_CONFIGURED", "The report model is not configured.")
        payload = {
            "model": self.settings.llm_model,
            "messages": [
                {
                    "role": "system",
                    "content": SYSTEM_PROMPT_ZH if language == "zh" else SYSTEM_PROMPT_EN,
                },
                {
                    "role": "user",
                    "content": _build_user_prompt(
                        target=target,
                        persona=persona,
                        language=language,
                        custom_goal=custom_goal,
                        facts=facts,
                    ),
                },
            ],
            "temperature": 0.7,
            "max_tokens": self.settings.llm_max_output_tokens,
            "response_format": {"type": "json_object"},
        }
        request = urllib.request.Request(
            f"{self.settings.llm_base_url}/chat/completions",
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.settings.llm_api_key}",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=self.settings.llm_timeout_seconds) as response:
                body = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            raise LlmError("LLM_HTTP_ERROR", f"The report model returned HTTP {exc.code}.") from exc
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
            raise LlmError("LLM_UNAVAILABLE", "The report model could not be reached.") from exc

        try:
            content = body["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise LlmError("LLM_BAD_OUTPUT", "The report model response was empty.") from exc
        data = _extract_json(str(content))
        validated = _validate(data, language, facts)
        return Narrative(data=validated, usage=body.get("usage") or {})

    def answer_followup(
        self,
        *,
        report: dict[str, Any],
        persona: Persona,
        question: str,
        history: list[dict[str, Any]],
        language: str,
    ) -> FollowupAnswer:
        if not self.settings.llm_ready:
            raise LlmError("LLM_NOT_CONFIGURED", "The report model is not configured.")
        context = _followup_context(report, persona, language)
        history_lines = []
        for item in history[-3:]:
            history_lines.append(f"Q: {_clean(item.get('question'), 240)}\nA: {_clean(item.get('answer'), 400)}")
        system = (
            "你是刚刚体验过这个网站的同一位体验官。只根据报告事实回答追问，保持第一人称和原来的语气。"
            "用 2-5 句大白话，不出现接口路径、堆栈、HTTP 状态码或代码黑话；不确定就直说不确定。"
            "只返回 JSON：{\"answer\":\"...\",\"evidence\":[{\"label\":\"截图或步骤标签\",\"step\":\"步骤名\"}]}。"
            if language == "zh"
            else "You are the same reviewer who just tried this website. Answer follow-up questions only from the report facts, in first person and in the same voice. Use 2-5 plain sentences, no API paths, stack traces, HTTP codes or code jargon; say when you are unsure. Return JSON only: {\"answer\":\"...\",\"evidence\":[{\"label\":\"screenshot or step label\",\"step\":\"step name\"}]}."
        )
        user = (
            f"Website: {report.get('targetUrl')}\n"
            f"Reviewer: {persona.name_zh if language == 'zh' else persona.name_en}\n"
            f"Question: {_clean(question, 500)}\n"
            + ("Recent history:\n" + "\n".join(history_lines) + "\n" if history_lines else "")
            + "Report context (JSON):\n"
            + json.dumps(context, ensure_ascii=False)
        )
        payload = {
            "model": self.settings.llm_model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "temperature": 0.7,
            "max_tokens": self.settings.followup_max_output_tokens,
            "response_format": {"type": "json_object"},
        }
        request = urllib.request.Request(
            f"{self.settings.llm_base_url}/chat/completions",
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {self.settings.llm_api_key}"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=self.settings.llm_timeout_seconds) as response:
                body = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            raise LlmError("LLM_HTTP_ERROR", f"The follow-up model returned HTTP {exc.code}.") from exc
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
            raise LlmError("LLM_UNAVAILABLE", "The follow-up model could not be reached.") from exc
        try:
            content = body["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise LlmError("LLM_BAD_OUTPUT", "The follow-up model response was empty.") from exc
        data = _extract_json(str(content))
        answer = _clean(data.get("answer"), 1400)
        if not answer:
            raise LlmError("LLM_BAD_OUTPUT", "The follow-up answer was empty.")
        evidence = []
        for item in data.get("evidence") or []:
            if not isinstance(item, dict):
                continue
            label = _clean(item.get("label"), 120)
            step = _clean(item.get("step"), 120)
            if label.lower() in {"screenshot or step label", "截图或步骤标签"}:
                label = step
            if label or step:
                evidence.append({"label": label, "step": step})
        return FollowupAnswer(
            data={"answer": answer, "evidence": evidence[:3]},
            usage=body.get("usage") or {},
        )

    def write_joint(
        self,
        *,
        target: str,
        audits: list[dict[str, Any]],
        language: str,
    ) -> JointNarrative:
        if not self.settings.llm_ready:
            raise LlmError("LLM_NOT_CONFIGURED", "The report model is not configured.")
        compact = []
        for audit in audits[:3]:
            compact.append(
                {
                    "persona": audit.get("persona", {}).get("name") or audit.get("persona_id"),
                    "score": audit.get("score"),
                    "verdict": _clean(audit.get("verdict"), 240),
                    "churn_points": audit.get("churn_points") or [],
                    "retention_moments": audit.get("retention_moments") or [],
                    "visual_findings": (audit.get("visual_findings") or [])[:4],
                    "top3": audit.get("top3") or [],
                }
            )
        if language == "zh":
            system = (
                "你是 TrialLens 的会诊主持人。基于多位体验官各自的报告，写一份横向对比，不要复述所有细节。"
                "只返回 JSON：{\"summary\":\"一句话总览\",\"consensus\":[{\"title\":\"...\",\"detail\":\"...\",\"personas\":[\"...\"]}],"
                "\"divergences\":[{\"topic\":\"...\",\"positions\":[{\"persona\":\"...\",\"position\":\"...\"}],\"why_it_matters\":\"...\"}],"
                "\"top3\":[{\"title\":\"...\",\"why\":\"...\",\"expected_effect\":\"...\"}]}。"
                "共识 1-4 条，分歧 1-3 条，Top3 必须 3 条。用大白话。"
            )
            user = f"网站：{target}\n各体验官报告（JSON）：\n{json.dumps(compact, ensure_ascii=False)}"
        else:
            system = (
                "You are the TrialLens joint-audit lead. Compare the reviewers' reports and write the cross-persona view. "
                "Return JSON only: {\"summary\":\"one-line overview\",\"consensus\":[{\"title\":\"...\",\"detail\":\"...\",\"personas\":[\"...\"]}],"
                "\"divergences\":[{\"topic\":\"...\",\"positions\":[{\"persona\":\"...\",\"position\":\"...\"}],\"why_it_matters\":\"...\"}],"
                "\"top3\":[{\"title\":\"...\",\"why\":\"...\",\"expected_effect\":\"...\"}]}. "
                "Give 1-4 consensus items, 1-3 divergences and exactly 3 top3 items. Use plain language."
            )
            user = f"Website: {target}\nReviewer reports (JSON):\n{json.dumps(compact, ensure_ascii=False)}"
        payload = {
            "model": self.settings.llm_model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "temperature": 0.6,
            "max_tokens": self.settings.joint_comparison_max_tokens,
            "response_format": {"type": "json_object"},
        }
        request = urllib.request.Request(
            f"{self.settings.llm_base_url}/chat/completions",
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {self.settings.llm_api_key}"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=self.settings.llm_timeout_seconds) as response:
                body = json.loads(response.read().decode("utf-8"))
            content = body["choices"][0]["message"]["content"]
            data = _extract_json(str(content))
            return JointNarrative(data=_validate_joint(data, language), usage=body.get("usage") or {})
        except (urllib.error.URLError, TimeoutError, KeyError, IndexError, TypeError, json.JSONDecodeError, LlmError):
            return JointNarrative(data=fallback_comparison(audits, language), usage={}, fallback=True)


def _followup_context(report: dict[str, Any], persona: Persona, language: str) -> dict[str, Any]:
    audits = report.get("audits") or []
    audit = None
    for item in audits:
        if (item.get("persona") or {}).get("id") == persona.id:
            audit = item
            break
    source = audit or report
    screenshots = report.get("screenshots") or []
    persona_name = (source.get("persona") or {}).get("name") or (
        persona.name_zh if language == "zh" else persona.name_en
    )
    return {
        "target": report.get("targetUrl"),
        "reviewer": _clean(persona_name, 120),
        "score": source.get("score"),
        "verdict": _clean(source.get("verdict"), 300),
        "first_impression": _clean(source.get("firstImpression") or source.get("first_impression"), 700),
        "journey": [
            {
                "step": _clean(item.get("step"), 100),
                "detail": _clean(item.get("detail"), 300),
                "wait_seconds": _as_float(item.get("wait_seconds")),
                "feeling": item.get("feeling"),
            }
            for item in (source.get("journey") or [])[:8]
        ],
        "churn_points": (source.get("churnPoints") or source.get("churn_points") or [])[:5],
        "retention_moments": (source.get("retentionMoments") or source.get("retention_moments") or [])[:4],
        "visual_findings": (source.get("visualFindings") or source.get("visual_findings") or [])[:5],
        "top3": (source.get("top3") or [])[:3],
        "screenshots": [{"label": _clean(item.get("label"), 80), "caption": _clean(item.get("caption"), 100)} for item in screenshots[:8]],
        "metrics": report.get("metrics") or {},
    }


def _validate_joint(data: dict[str, Any], language: str) -> dict[str, Any]:
    summary = _clean(data.get("summary"), 300)
    if not summary:
        raise LlmError("LLM_BAD_OUTPUT", "The joint summary is missing.")
    consensus = []
    for item in data.get("consensus") or []:
        if not isinstance(item, dict):
            continue
        title = _clean(item.get("title"), 160)
        detail = _clean(item.get("detail"), 400)
        personas = [_clean(value, 80) for value in (item.get("personas") or []) if value]
        if title:
            consensus.append({"title": title, "detail": detail, "personas": personas})
    divergences = []
    for item in data.get("divergences") or []:
        if not isinstance(item, dict):
            continue
        topic = _clean(item.get("topic"), 160)
        why = _clean(item.get("why_it_matters"), 300)
        positions = []
        for position in item.get("positions") or []:
            if not isinstance(position, dict):
                continue
            persona = _clean(position.get("persona"), 80)
            stance = _clean(position.get("position"), 300)
            if persona or stance:
                positions.append({"persona": persona, "position": stance})
        if topic:
            divergences.append({"topic": topic, "positions": positions, "why_it_matters": why})
    top3 = []
    for item in data.get("top3") or []:
        if not isinstance(item, dict):
            continue
        title = _clean(item.get("title"), 160)
        why = _clean(item.get("why"), 300)
        effect = _clean(item.get("expected_effect"), 300)
        if title:
            top3.append({"title": title, "why": why, "expected_effect": effect})
    if len(top3) != 3:
        raise LlmError("LLM_BAD_OUTPUT", "The joint report must contain exactly three recommendations.")
    return {
        "summary": summary,
        "consensus": consensus[:4],
        "divergences": divergences[:3],
        "top3": top3,
        "fallback": False,
    }


def fallback_comparison(audits: list[dict[str, Any]], language: str) -> dict[str, Any]:
    zh = language == "zh"
    names = [(audit.get("persona") or {}).get("name") or audit.get("persona_id") or "reviewer" for audit in audits]
    scores = [int(audit.get("score") or 0) for audit in audits]
    summary = (
        f"共 {len(audits)} 位体验官完成评审，评分在 {min(scores) if scores else 0}–{max(scores) if scores else 0} 之间。"
        if zh
        else f"{len(audits)} reviewers completed the audit, with scores between {min(scores) if scores else 0} and {max(scores) if scores else 0}."
    )
    consensus = []
    if audits:
        consensus.append(
            {
                "title": "需要优先处理的共同卡点" if zh else "The shared friction to fix first",
                "detail": (audits[0].get("churn_points") or [{}])[0].get("moment")
                if audits[0].get("churn_points")
                else ("多位体验官都在首屏或价格信息上停顿。" if zh else "Reviewers stalled on the first screen or pricing."),
                "personas": names,
            }
        )
    topics = []
    if len(audits) >= 2:
        topics.append(
            {
                "topic": "价格与信任证据" if zh else "Pricing and proof",
                "positions": [
                    {"persona": names[index], "position": _clean(audit.get("verdict"), 240)}
                    for index, audit in enumerate(audits[:3])
                ],
                "why_it_matters": "不同角色的耐心阈值不同，最低分角色的卡点通常最先影响转化。"
                if zh
                else "Different personas hit different trust thresholds; the lowest score usually predicts conversion loss.",
            }
        )
    top3 = []
    for audit in sorted(audits, key=lambda item: int(item.get("score") or 0)):
        for item in audit.get("top3") or []:
            if item.get("title") and all(existing["title"] != item["title"] for existing in top3):
                top3.append(
                    {
                        "title": _clean(item.get("title"), 160),
                        "why": _clean(item.get("why"), 300),
                        "expected_effect": _clean(item.get("expected_effect"), 300),
                    }
                )
            if len(top3) >= 3:
                break
        if len(top3) >= 3:
            break
    while len(top3) < 3:
        top3.append({"title": "补充证据并减少首屏选择" if zh else "Add proof and reduce first-screen choices", "why": "", "expected_effect": ""})
    return {"summary": summary, "consensus": consensus, "divergences": topics, "top3": top3, "fallback": True}
