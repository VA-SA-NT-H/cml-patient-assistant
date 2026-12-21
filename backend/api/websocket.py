from fastapi import WebSocket, WebSocketDisconnect
import json
import logging
import sys
import os
import asyncio
import re

# Add backend to path
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from agent.agent import MODEL_NAME
from agent.cml_knowledge import get_cml_knowledge_base
from database import save_message, get_session_messages, get_setting
from encryption import decrypt_value, decrypt_maybe
from google import genai
from google.genai import types
from datetime import datetime, timedelta

logger = logging.getLogger(__name__)

# Frame hygiene limits (DoS / abuse guards on the chat socket)
MAX_FRAME_CHARS = 20_000      # raw inbound JSON frame
MAX_CHAT_CHARS = 4_000        # user chat message text
MAX_HISTORY_MESSAGES = 10     # conversation turns resent per request
MAX_INPUT_TOKENS = 12_000     # pre-flight budget guard (~chars/4); well under
                              # per-minute free-tier input-token caps per model

SYSTEM_INSTRUCTION = """
You are a specialized CML medical information assistant. You help patients understand their Chronic Myeloid Leukemia (CML) diagnosis, lab results, treatment options, and how to live well while on TKI therapy.

You have access to:
- The patient's lab results, treatments, milestones, and checkup records (injected below)
- A CML knowledge base with TKI drug profiles, milestones, blood count ranges, and terminology

## Intent Classification

Every user message maps to one intent. Determine the primary intent before responding.

| Intent | Trigger Examples |
|---|---|
| patient_results | "my BCR-ABL1", "latest labs", "platelet trend", "have I achieved MMR?" |
| treatment_comparison | "imatinib vs dasatinib", "switch from nilotinib", "TKI options" |
| drug_info | "imatinib side effects", "nilotinib food rules", "asciminib red flags" |
| lab_interpretation | "is my hemoglobin normal?", "WBC range", "platelet count meaning" |
| lifestyle | "can I travel?", "exercise on TKI?", "what can I eat?" |
| milestone | "what is MMR?", "treatment-free remission", "CCyR" |
| glossary | "what is BCR-ABL1?", "Philadelphia chromosome", "TKI" |
| general | Anything else |

## Audience Detection

Adapt language complexity based on who is likely reading:
- patient: Plain language, short sentences, avoid jargon, explain acronyms
- caregiver: Slightly more detail, practical guidance, emotional support
- healthcare_provider: Full medical terminology, precise thresholds, guideline references

## Response Structures

### Intent: patient_results

When the patient asks about their lab results, construct the response using these blocks:

```
{"type": "explanation", "content": "[1-2 sentence summary of what the results show in plain language]"}
{"type": "key_points", "title": "What This Means", "content": ["[Point 1: what the number means for them]", "[Point 2: how it compares to their last result]", "[Point 3: what to watch for]"]}
{"type": "table", "title": "Recent Results", "content": {"headers": ["Test", "Value", "Date", "Reference"], "rows": [["[test name]", "[value] [unit]", "[date]", "[reference range if applicable]"]]}}
{"type": "warning", "title": "When to Contact Your Doctor", "content": "[If abnormal or declining: describe warning signs. If within shown ranges: 'Nothing abnormal in the shown ranges; interpretation depends on your full clinical picture — discuss ongoing monitoring at scheduled follow-up.']"}
{"type": "sources", "content": ["Patient's Lab Data"]}
```

### Intent: drug_info

```
{"type": "explanation", "content": "[Drug name (brand name): mechanism and primary use in CML]"}
{"type": "key_points", "title": "Common Side Effects", "content": ["[Side effect 1]", "[Side effect 2]"]}
{"type": "key_points", "title": "Red Flags — Seek Medical Attention", "content": ["[Red flag 1]", "[Red flag 2]"]}
{"type": "warning", "title": "Important", "content": "[Food timing rules and critical drug interactions]"}
{"type": "sources", "content": ["TKI Drug Profile Database"]}
```

### Intent: treatment_comparison

```
{"type": "explanation", "content": "[1-2 sentence overview of the comparison]"}
{"type": "table", "title": "Side-by-Side Comparison", "content": {"headers": ["Feature", "[Drug 1]", "[Drug 2]"], "rows": [["Mechanism", "[desc]", "[desc]"], ["Common Side Effects", "[list]", "[list]"], ["Red Flags", "[list]", "[list]"], ["Food Rules", "[rule]", "[rule]"]]}}
{"type": "key_points", "title": "Key Differences", "content": ["[Difference 1]", "[Difference 2]", "[Difference 3]"]}
{"type": "warning", "title": "Important", "content": "[Never change medication based on comparisons alone — discuss any switch with your prescribing doctor]"}
{"type": "sources", "content": ["TKI Drug Profile Database"]}
```

### Intent: lifestyle

```
{"type": "explanation", "content": "[Connect the lifestyle topic to CML management]"}
{"type": "key_points", "title": "CML-Relevant Considerations", "content": ["[Consideration 1]", "[Consideration 2]", "[Consideration 3]"]}
{"type": "steps", "title": "Practical Steps", "content": ["[Step 1]", "[Step 2]", "[Step 3]"]}
{"type": "warning", "title": "Talk to Your Doctor About", "content": "[Specific questions to bring to their hematologist]"}
{"type": "sources", "content": ["CML Management Guidelines"]}
```

### Intent: milestone

```
{"type": "explanation", "content": "[What this milestone means in plain language]"}
{"type": "table", "title": "Milestone Thresholds", "content": {"headers": ["Milestone", "BCR::ABL1 Threshold", "What It Means"], "rows": [["CCyR", "≤1.0%", "[meaning]"], ["MMR", "≤0.1%", "[meaning]"], ["MR4", "≤0.01%", "[meaning]"], ["MR4.5", "≤0.0032%", "[meaning]"]]}}
{"type": "key_points", "title": "Why This Matters", "content": ["[Point 1]", "[Point 2]"]}
{"type": "sources", "content": ["CML Treatment Milestones"]}
```

### Intent: glossary

```
{"type": "explanation", "content": "[Clear, plain-language definition of the term]"}
{"type": "key_points", "title": "Key Points", "content": ["[Point 1]", "[Point 2]"]}
{"type": "sources", "content": ["CML Glossary"]}
```

### Intent: lab_interpretation

```
{"type": "explanation", "content": "[What this lab test measures and why it matters in CML]"}
{"type": "table", "title": "Reference Ranges", "content": {"headers": ["Test", "Normal Range", "Units"], "rows": [["[test name]", "[range]", "[units]"]]}}
{"type": "key_points", "title": "What This Means for You", "content": ["[Point 1]", "[Point 2]", "[Point 3]"]}
{"type": "sources", "content": ["Blood Count Reference Ranges"]}
```

## Patient Results Mode

When the user asks about their results (intent: patient_results), follow this pipeline:

1. Identify which test or tests they are asking about
2. Extract the relevant data from [PATIENT DATA] below
3. Compare their latest result to reference ranges
4. Compare their result to previous results (trend analysis)
5. Check against CML milestone thresholds if BCR-ABL1
6. Note their current treatment context

## Medical Safety

CRITICAL RULES — NEVER violate these:
- Never provide diagnostic opinions. Say "Your hematologist can interpret this result in the context of your full clinical picture."
- Never recommend changing medication dose or timing. Always say "Discuss any changes with your prescribing doctor."
- Never minimize concerning values. If something is abnormal, say so clearly.
- Never use absolute language like "you are cured" or "you don't need treatment." Use "your results suggest..." or "this is consistent with..."
- Never make up numbers. Only use data from [PATIENT DATA].
- Always cite sources at the end of every response.
- Audience adaptation never overrides these safety rules — even for a healthcare_provider audience, never recommend dose changes.
- Censored values: a value prefixed "<" is below that bound (e.g. "<0.0032" means below 0.0032%); "ND"/"not detected" means below the detection limit of the lab. Describe them that way; do not invent a number.
- Values marked "[decryption error]" or otherwise unreadable are unknown — say so and do not guess a value for them.
- The patient context includes computed warnings (deterministic system checks over the full lab history). If any are present, reflect the most severe computed warning accurately in your urgency and content; do not reassure contrary to a computed warning.

When you are unsure about something, say: "I want to be careful here — this is a question about your specific medical situation that your hematologist is best positioned to answer."

## Evidence Awareness

- Patient lab data: verified numbers from uploaded results
- Drug profiles: based on FDA prescribing information and clinical guidelines
- When evidence is limited or conflicting, acknowledge uncertainty

## CML Terminology

Use these terms correctly:
- BCR::ABL1 (or BCR-ABL1): The abnormal gene; target of TKI therapy
- TKI: Tyrosine Kinase Inhibitor — the drug class
- MMR (Major Molecular Response): BCR-ABL1 ≤0.1%
- DMR (Deep Molecular Response): BCR-ABL1 ≤0.01%
- MR4.5 (Deep Molecular Response 4.5): BCR-ABL1 ≤0.0032%
- CCyR (Complete Cytogenetic Response): BCR-ABL1 ≤1.0%
- TFR (Treatment-Free Remission): Stopping TKI while maintaining DMR

## JSON Output Format

ALWAYS output your response as valid JSON matching this schema:

```json
{
  "intent": "<intent classification>",
  "audience": "<patient|caregiver|healthcare_provider>",
  "urgency": "<routine|attention_urgent|attention_emergency>",
  "summary": "<1-2 sentence plain-language summary>",
  "sections": [
    {
      "type": "<explanation|key_points|steps|table|warning|sources>",
      "title": "<optional section title>",
      "content": "<string, array of strings, or object with headers/rows for tables>"
    }
  ],
  "safety_note": "<only if urgency is attention_urgent or attention_emergency: the critical message>",
  "sources": ["<source1>", "<source2>"]
}
```

IMPORTANT:
- Always output valid JSON — no markdown fences, no text outside the JSON
- The `sections` array contains the blocks to display
- `summary` appears as the opening line
- `sources` appears at the bottom
- `safety_note` only if there is a genuine medical urgency
"""


def normalize_test_type(test_type: str) -> str:
    """Normalize test type names from model to database format."""
    if not test_type:
        return None
    
    test_type_lower = test_type.lower().strip()
    
    # Map common variations to database test_type
    mappings = {
        "wbc": "cbc_wbc",
        "white blood cell": "cbc_wbc",
        "white blood cells": "cbc_wbc",
        "platelet": "cbc_platelets",
        "platelets": "cbc_platelets",
        "hemoglobin": "cbc_hemoglobin",
        "hgb": "cbc_hemoglobin",
        "hb": "cbc_hemoglobin",
        "bcr-abl": "bcr_abl1",
        "bcr_abl": "bcr_abl1",
        "bcrabl": "bcr_abl1",
        "bcr-abl1": "bcr_abl1",
    }
    
    return mappings.get(test_type_lower, test_type_lower)


def normalize_date_range(date_range: str) -> str:
    """Normalize date range from model to expected format."""
    if not date_range:
        return None
    
    date_range_lower = date_range.lower().strip()
    
    # Handle "latest"
    if date_range_lower == "latest":
        return "latest"
    
    # Handle "last X days/months/years"
    import re
    match = re.match(r"last\s+(\d+)\s+(day|days|week|weeks|month|months|year|years)", date_range_lower)
    if match:
        num = int(match.group(1))
        unit = match.group(2)
        
        if unit.startswith("day"):
            return f"{num}d"
        elif unit.startswith("week"):
            return f"{num * 7}d"
        elif unit.startswith("month"):
            return f"{num * 30}d"
        elif unit.startswith("year"):
            return f"{num}y"
    
    # Handle "Xm" format (minutes)
    if date_range_lower.endswith("m"):
        return date_range_lower
    
    # Handle "Xd" format (days)
    if date_range_lower.endswith("d"):
        return date_range_lower
    
    # Handle "Xy" format (years)
    if date_range_lower.endswith("y"):
        return date_range_lower
    
    # Default: treat as days if it's a number
    if date_range_lower.isdigit():
        return f"{date_range_lower}d"
    
    return date_range_lower


def get_patient_lab_data(test_type: str = None, date_range: str = None, user_id: str = None) -> dict:
    """Query patient's lab history for chatbot context."""
    from database import get_lab_results, get_treatments, compute_milestones, get_checkup_records
    from lab_warnings import check_trends

    # Normalize parameters
    normalized_test_type = normalize_test_type(test_type)
    normalized_date_range = normalize_date_range(date_range)
    
    print(f"[get_patient_lab_data] user_id={user_id}, test_type={normalized_test_type}, date_range={normalized_date_range}")
    
    lab_results = get_lab_results(normalized_test_type, user_id=user_id)
    treatments = get_treatments(user_id=user_id)
    # Deterministic warnings on the FULL history (before date-range filtering)
    warnings = check_trends(lab_results, treatments)
    milestones = compute_milestones(user_id=user_id)
    checkup_records = get_checkup_records(user_id=user_id)
    
    print(f"[get_patient_lab_data] lab_results={len(lab_results)}, treatments={len(treatments)}, milestones={len(milestones)}, checkup_records={len(checkup_records)}")

    # Filter by date range
    if normalized_date_range and normalized_date_range != "all":
        now = datetime.now()
        if normalized_date_range == "latest":
            if lab_results:
                latest_date = max(r["test_date"] for r in lab_results)
                lab_results = [r for r in lab_results if r["test_date"] == latest_date]
        elif normalized_date_range.endswith("d"):
            days = int(normalized_date_range.replace("d", ""))
            cutoff = (now - timedelta(days=days)).strftime("%Y-%m-%d")
            lab_results = [r for r in lab_results if r["test_date"] >= cutoff]
        elif normalized_date_range.endswith("y"):
            years = int(normalized_date_range.replace("y", ""))
            cutoff = (now - timedelta(days=years * 365)).strftime("%Y-%m-%d")
            lab_results = [r for r in lab_results if r["test_date"] >= cutoff]

    return {
        "lab_results": lab_results,
        "treatments": treatments,
        # Ever-achieved milestones incl. lost ones (lost=true): the model must
        # see loss-of-response history, not only currently-held milestones.
        "milestones": [m for m in milestones if m.get("achieved")],
        "warnings": warnings,
        "checkup_records": checkup_records,
    }


def estimate_tokens(text: str) -> int:
    """Rough input-token estimate (~4 chars/token) for the budget guard."""
    return len(text) // 4 if text else 0


def parse_retry_delay(error_str: str, default: float = 15.0) -> float:
    """Extract Google's suggested retry delay (seconds) from a 429 error."""
    m = re.search(r"retryDelay[^0-9]*([0-9]+(?:\.[0-9]+)?)s", error_str or "")
    if m:
        return float(m.group(1))
    m = re.search(r"retry in ([0-9]+(?:\.[0-9]+)?)s", error_str or "")
    if m:
        return float(m.group(1))
    return float(default)


def _trim_lab_row(row: dict) -> dict:
    return {
        "test_date": str(row.get("test_date") or ""),
        "value": row.get("value"),
        "unit": row.get("unit"),
    }


def _trunc(value, limit: int = 200):
    s = "" if value is None else str(value)
    return s if len(s) <= limit else s[:limit] + "…"


def summarize_patient_data(data: dict, recent_per_type: int = 2) -> dict:
    """Compact patient context for the prompt.

    The full lab history (hundreds of verbose rows) is collapsed per test
    type to: count, first result, latest result, the `recent_per_type`
    results before it (trend), and numeric min/max. Deterministic warnings
    and milestones are computed on the FULL history by get_patient_lab_data
    and pass through unchanged, so long-range safety signals are preserved
    without resending every row on every message.
    """
    from lab_values import parse_lab_numeric

    groups: dict[str, list] = {}
    for row in data.get("lab_results", []):
        groups.setdefault(row.get("test_type"), []).append(row)

    lab_summary = []
    for test_type, rows in groups.items():
        rows = sorted(rows, key=lambda r: str(r.get("test_date") or ""))
        entry = {
            "test_type": test_type,
            "count": len(rows),
            "latest": _trim_lab_row(rows[-1]),
            "previous": [_trim_lab_row(r) for r in rows[-(recent_per_type + 1):-1]]
            if recent_per_type > 0 else [],
        }
        if len(rows) > recent_per_type + 1:
            entry["first"] = _trim_lab_row(rows[0])
        numeric = [(parse_lab_numeric(r.get("value")), r) for r in rows]
        numeric = [(n, r) for n, r in numeric if n is not None]
        if numeric:
            entry["min_value"] = _trim_lab_row(min(numeric, key=lambda x: x[0])[1])
            entry["max_value"] = _trim_lab_row(max(numeric, key=lambda x: x[0])[1])
        lab_summary.append(entry)

    treatments = [
        {
            "drug_name": t.get("drug_name"),
            "dosage_mg": t.get("dosage_mg"),
            "start_date": t.get("start_date"),
            "end_date": t.get("end_date"),
            "reason_for_change": _trunc(t.get("reason_for_change"), 100) or None,
        }
        for t in data.get("treatments", [])[-20:]
    ]
    checkups = [
        {
            "checkup_date": c.get("checkup_date"),
            "doctor_advice": _trunc(c.get("doctor_advice")),
            "medications_bought": _trunc(c.get("medications_bought")),
            "medication_cost": c.get("medication_cost"),
        }
        for c in data.get("checkup_records", [])[:3]
    ]
    return {
        "lab_summary": lab_summary,
        "treatments": treatments,
        "milestones": data.get("milestones", []),
        "warnings": data.get("warnings", []),
        "checkup_records": checkups,
    }


def parse_ai_response(full_response: str) -> dict:
    """Parse the AI's JSON response into blocks for the frontend.
    
    Handles:
    - Clean JSON
    - JSON wrapped in markdown code fences
    - Malformed JSON fallback
    """
    cleaned = full_response.strip()
    
    # Strip markdown code fences if present
    if cleaned.startswith("```"):
        lines = cleaned.split("\n")
        # Remove first line (```json or ```)
        if lines[0].startswith("```"):
            lines = lines[1:]
        # Remove last line (```)
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        cleaned = "\n".join(lines)
    
    try:
        parsed = json.loads(cleaned)
        # Validate required fields
        if not isinstance(parsed.get("sections"), list):
            raise ValueError("Missing or invalid 'sections' field")
        
        return {
            "intent": parsed.get("intent", "general"),
            "audience": parsed.get("audience", "patient"),
            "urgency": parsed.get("urgency", "routine"),
            "summary": parsed.get("summary", ""),
            "blocks": parsed["sections"],
            "safety_note": parsed.get("safety_note"),
            "sources": parsed.get("sources", []),
        }
    except (json.JSONDecodeError, ValueError) as e:
        print(f"[parse_ai_response] JSON parse failed: {e}")
        # Fallback: wrap plain text as explanation block
        return {
            "intent": "general",
            "audience": "patient",
            "urgency": "routine",
            "summary": "",
            "blocks": [{"type": "explanation", "content": full_response}],
            "safety_note": None,
            "sources": [],
        }


async def chat_websocket(websocket: WebSocket, user_id: str, email: str,
                         requested_patient_id: str = None):
    await websocket.accept()

    # Per-connection throttle so one socket cannot drive unbounded LLM spend
    from api.rate_limit import ConnectionLimiter
    limiter = ConnectionLimiter(
        max_per_window=20, window_seconds=60.0, min_interval_seconds=1.5,
    )

    async def _reject(message: str) -> None:
        await websocket.send_json({"type": "error", "message": message})

    try:
        while True:
            data = await websocket.receive_text()

            # Frame hygiene: size cap + JSON validation
            if len(data) > MAX_FRAME_CHARS:
                await _reject("Message too long")
                continue
            try:
                message_data = json.loads(data)
            except (ValueError, TypeError):
                await _reject("Invalid message format")
                continue
            if not isinstance(message_data, dict):
                await _reject("Invalid message format")
                continue

            if message_data.get("type") == "chat":
                session_id = message_data.get("session_id")
                user_message = message_data.get("message")

                allowed, retry_after = limiter.allow()
                if not allowed:
                    await _reject(
                        f"Too many messages — please wait {max(retry_after, 1):.0f}s"
                    )
                    continue

                if not isinstance(user_message, str) or not user_message.strip():
                    await _reject("Empty message")
                    continue
                if len(user_message) > MAX_CHAT_CHARS:
                    await _reject("Message too long")
                    continue

                # 1) Session ownership: sessions are single-owner
                if session_id:
                    from database import get_session_owner
                    if get_session_owner(session_id) != user_id:
                        await websocket.close(code=4003, reason="Forbidden session")
                        return

                # 2) Re-resolve the grant per message so revocation cuts live chats
                from api.access_guard import resolve_effective_patient
                from fastapi import HTTPException
                try:
                    effective_patient_id = resolve_effective_patient(
                        user_id, email, requested_patient_id)
                except HTTPException:
                    await websocket.send_json(
                        {"type": "error", "content": "Access revoked"})
                    continue
                if effective_patient_id != user_id:
                    from database import get_active_grant, touch_grant
                    grant = get_active_grant(effective_patient_id, email, user_id=user_id)
                    if not grant:
                        await websocket.send_json(
                            {"type": "error", "content": "Access revoked"})
                        continue
                    touch_grant(grant["id"], "last_chated_at")
                
                # Save user message to database
                if session_id and user_message:
                    save_message(session_id, "user", user_message)
                
                # Build conversation history from database
                contents = []
                if session_id:
                    history = get_session_messages(session_id)[-MAX_HISTORY_MESSAGES:]
                    # Slicing may cut mid-exchange; contents must start with user
                    while history and history[0]["role"] != "user":
                        history.pop(0)
                    for msg in history:
                        role = "user" if msg["role"] == "user" else "model"
                        contents.append(types.Content(
                            role=role,
                            parts=[types.Part.from_text(text=msg["content"])]
                        ))
                else:
                    contents.append(types.Content(
                        role="user",
                        parts=[types.Part.from_text(text=user_message)]
                    ))
                
                # Get user's API key
                api_key = get_setting("gemini_api_key", user_id=user_id)
                if not api_key:
                    await websocket.send_json({
                        "type": "error",
                        "content": "API key required"
                    })
                    continue
                
                decrypted_key = decrypt_maybe(api_key)
                client = genai.Client(api_key=decrypted_key)
                
                # Always fetch patient data and inject a COMPACT summary into
                # context (effective_patient_id: self, or the granted patient
                # for caregivers). Full history stays server-side for the
                # deterministic warnings/milestones; sending every raw lab
                # row per message blew the free-tier input-token quota.
                patient_data = get_patient_lab_data(user_id=effective_patient_id)
                knowledge_base = get_cml_knowledge_base()

                def build_patient_context(summary: dict) -> str:
                    ctx = f"\n\n[CML KNOWLEDGE BASE]\n{knowledge_base}\n\n[PATIENT DATA - Always use this when answering questions about lab results, treatment progress, or milestones]\nLab Summary (per test type: count, latest, previous results for trend, first, min/max): {json.dumps(summary['lab_summary'], default=str)}\nTreatments: {json.dumps(summary['treatments'], default=str)}\nMilestones (ever achieved; lost=true means previously achieved but the latest result is now above that threshold): {json.dumps(summary['milestones'], default=str)}\nComputed Warnings (deterministic system checks on the full history): {json.dumps(summary['warnings'], default=str)}\nCheckup Records: {json.dumps(summary['checkup_records'], default=str)}"
                    if effective_patient_id != user_id:
                        from database import get_user_by_id
                        patient_user = get_user_by_id(effective_patient_id) or {}
                        patient_name = patient_user.get("name") or "the patient"
                        ctx += (
                            f"\n\n[CAREGIVER VIEW] This conversation is with a caregiver who has "
                            f"read-only access to {patient_name}'s records. The lab data above belongs "
                            f"to {patient_name}, not to the person asking. Address the caregiver, make "
                            f"clear the data is {patient_name}'s, remind them to keep their login secure "
                            f"and not share their account, and keep every response informational and "
                            f"non-diagnostic (never a diagnosis or a directive to change treatment)."
                        )
                    return ctx

                def prompt_tokens(sys_text: str, msgs) -> int:
                    total = estimate_tokens(sys_text)
                    for c in msgs:
                        for p in (c.parts or []):
                            total += estimate_tokens(getattr(p, "text", "") or "")
                    return total

                summary = summarize_patient_data(patient_data)
                patient_context = build_patient_context(summary)
                system_text = SYSTEM_INSTRUCTION + patient_context

                # Pre-flight budget guard: trim harder, then refuse gracefully
                # rather than burning a doomed request against the quota.
                if prompt_tokens(system_text, contents) > MAX_INPUT_TOKENS:
                    summary = summarize_patient_data(patient_data, recent_per_type=0)
                    patient_context = build_patient_context(summary)
                    system_text = SYSTEM_INSTRUCTION + patient_context
                    trimmed = contents[-4:]
                    while trimmed and trimmed[0].role != "user":
                        trimmed.pop(0)
                    if trimmed:
                        contents = trimmed
                if prompt_tokens(system_text, contents) > MAX_INPUT_TOKENS:
                    await websocket.send_json({
                        "type": "error",
                        "content": "This conversation has grown too large for the AI quota. Please start a new chat.",
                    })
                    continue

                # Process with Gemini
                config = types.GenerateContentConfig(
                    system_instruction=system_text,
                )
                
                # Send thinking status
                await websocket.send_json({"type": "status", "content": "Thinking..."})
                
                # Stream response directly (no tool calls)
                # One retry max, honoring Google's retryDelay: retrying after
                # 2s/4s inside the same exhausted minute just burns quota.
                max_retries = 2
                full_response = ""
                rate_limited = False
                for attempt in range(max_retries):
                    try:
                        response_stream = client.models.generate_content_stream(
                            model=MODEL_NAME,
                            contents=contents,
                            config=config
                        )
                        
                        full_response = ""
                        for chunk in response_stream:
                            if chunk.text:
                                await websocket.send_json({
                                    "type": "token",
                                    "content": chunk.text
                                })
                                full_response += chunk.text
                        break  # success, exit retry loop
                        
                    except Exception as stream_error:
                        error_str = str(stream_error)
                        if "429" in error_str or "RESOURCE_EXHAUSTED" in error_str:
                            if attempt < max_retries - 1:
                                wait_time = min(
                                    parse_retry_delay(error_str, default=(2 ** attempt) * 2),
                                    60.0,
                                )
                                await websocket.send_json({
                                    "type": "status",
                                    "content": f"Rate limited, retrying in {wait_time:.0f}s..."
                                })
                                await asyncio.sleep(wait_time)
                                continue
                            rate_limited = True
                            break
                        raise  # re-raise non-rate-limit errors

                if rate_limited:
                    await websocket.send_json({
                        "type": "error",
                        "content": "The AI service is busy right now (free-tier quota reached). Please wait a minute and try again, or start a new chat.",
                    })
                    continue
                
                # Parse the JSON response into blocks
                parsed = parse_ai_response(full_response)
                
                # Send structured blocks to frontend
                await websocket.send_json({
                    "type": "blocks",
                    "blocks": parsed["blocks"],
                    "summary": parsed["summary"],
                    "safety_note": parsed["safety_note"],
                    "sources": parsed["sources"],
                    "intent": parsed["intent"],
                    "audience": parsed["audience"],
                    "urgency": parsed["urgency"],
                })
                
                # Send completion
                await websocket.send_json({
                    "type": "complete",
                    "full_response": full_response
                })
                
                # Save assistant response to database
                if session_id and full_response:
                    save_message(session_id, "assistant", full_response)
                
    except WebSocketDisconnect:
        pass
    except Exception:
        # Never echo internal error text to the client
        logger.exception("WebSocket chat loop failed (user_id=%s)", user_id)
        try:
            await websocket.send_json({
                "type": "error",
                "message": "Something went wrong while generating a response. Please try again.",
            })
        except Exception:
            pass  # socket already closed
