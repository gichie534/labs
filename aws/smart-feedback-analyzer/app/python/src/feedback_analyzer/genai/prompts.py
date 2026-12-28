"""Topic 7: Versioned prompt engineering templates (zero-shot vs few-shot) + Pydantic schemas.

Covers all three required GenAI tasks:
  1. Summarization (weekly executive summary + top themes),
  2. Classification (strict sentiment + complaint category JSON),
  3. Recommendation / Draft Email Reply (actionable reply to top customer concerns).
"""

from __future__ import annotations

import json
import re
from typing import Literal

from pydantic import BaseModel, Field

PROMPT_VERSION = "v1.0.0"


class ClassificationOutput(BaseModel):
    sentiment: Literal["POSITIVE", "NEGATIVE", "NEUTRAL", "MIXED"]
    category: Literal["shipping", "dashboard", "billing", "support", "product_quality", "other"]
    urgency: Literal["low", "medium", "high"]
    rationale: str = Field(min_length=5)


class EmailReplyDraft(BaseModel):
    issue_theme: str
    subject: str
    body: str


class WeeklySummaryOutput(BaseModel):
    executive_summary: str
    top_issues: list[str]
    recommended_actions: list[str]
    email_replies: list[EmailReplyDraft]


FEW_SHOT_CLASSIFICATION_EXAMPLES = """
Examples:
Input: "The new dashboard UI freezes whenever I filter by last 90 days."
Output: {"sentiment": "NEGATIVE", "category": "dashboard", "urgency": "high", "rationale": "Blocking UI performance issue affecting core analytics workflow."}

Input: "Product quality is awesome and express delivery arrived a day early!"
Output: {"sentiment": "POSITIVE", "category": "shipping", "urgency": "low", "rationale": "Strong praise for both product quality and delivery speed."}

Input: "I noticed a duplicate charge on my invoice #4821, please help."
Output: {"sentiment": "NEGATIVE", "category": "billing", "urgency": "high", "rationale": "Billing error requiring rapid verification and credit."}
""".strip()


def build_classification_prompt(feedback_text: str, *, few_shot: bool = True) -> str:
    header = (
        "Classify the customer feedback below and respond ONLY with a valid JSON object matching "
        'keys: "sentiment" (POSITIVE|NEGATIVE|NEUTRAL|MIXED), '
        '"category" (shipping|dashboard|billing|support|product_quality|other), '
        '"urgency" (low|medium|high), and "rationale" (brief string).'
    )
    if few_shot:
        return f"{header}\n\n{FEW_SHOT_CLASSIFICATION_EXAMPLES}\n\nInput: {feedback_text}\nOutput:"
    return f"{header}\n\nInput: {feedback_text}\nOutput:"


def build_weekly_summary_prompt(feedback_items: list[str], *, few_shot: bool = True) -> str:
    joined = "\n".join(f"- {item}" for item in feedback_items)
    schema_hint = (
        "Return ONLY valid JSON with keys: "
        '"executive_summary" (2-3 sentences), '
        '"top_issues" (list of up to 3 strings), '
        '"recommended_actions" (list of up to 3 strings), and '
        '"email_replies" (list of up to 3 objects with "issue_theme", "subject", "body").'
    )
    example = ""
    if few_shot:
        example = (
            "\nExample JSON:\n"
            '{"executive_summary": "Customers praised product quality but reported late express '
            'shipments and dashboard latency.", "top_issues": ["Shipping delays", '
            '"Dashboard slowness"], "recommended_actions": ["Issue proactive delay credits", '
            '"Promote v2.4.2 cache clear"], "email_replies": [{"issue_theme": "Shipping delays", '
            '"subject": "Update on your order delivery", "body": "We apologize for the delay and '
            'have applied a $15 credit to your account."}]}\n'
        )
    return (
        f"You are Sentilytics VP of Customer Experience. Analyze this week's customer feedback.\n"
        f"{schema_hint}{example}\nFeedback:\n{joined}\n\nJSON:"
    )


def build_recommendation_prompt(issue: str, faq_context: str) -> str:
    return (
        "You are a Sentilytics Customer Success specialist. Ground your answer strictly in the "
        "policy context below. Provide a concise, empathetic recommendation and next step.\n\n"
        f"Policy Context:\n{faq_context}\n\nCustomer Concern:\n{issue}\n\nResponse:"
    )


def extract_json_object(raw_text: str) -> dict:
    """Extract the first JSON object from an LLM response (handling optional markdown fences)."""
    cleaned = raw_text.strip()
    fence_match = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", cleaned, flags=re.DOTALL)
    if fence_match:
        cleaned = fence_match.group(1)
    else:
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start != -1 and end != -1 and end > start:
            cleaned = cleaned[start : end + 1]
    return json.loads(cleaned)
