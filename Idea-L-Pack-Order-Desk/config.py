"""Everything that is likely to change lives here (units, keywords, patterns)."""

# --- Optional AI (the key is read from the GROQ_API_KEY environment variable, never stored) ---
GROQ_MODEL = "openai/gpt-oss-20b"
GROQ_PRICE_PER_MILLION = {"openai/gpt-oss-20b": (0.17, 0.36), "openai/gpt-oss-120b": (0.33, 0.71)}  # USD in/out, Dec 2026

# --- Units -------------------------------------------------------------
PIECE_UNITS = {"pcs", "pc", "piece", "pieces"}
CARTON_UNITS = {"ctn", "ctns", "carton", "cartons"}
# Recognised as units, but deliberately NOT convertible -> REVIEW
OTHER_UNITS = {"box", "boxes", "set", "sets", "pack", "packs", "pallet", "pallets",
               "dozen", "dozens", "unit", "units", "roll", "rolls", "bag", "bags",
               "bundle", "bundles", "case", "cases", "kg", "ream", "reams"}

# --- Reference patterns ------------------------------------------------
# PO-A100, PO#4500, PO No: A100, P.O. A100 (but not "PO 50 pcs")
PO_PATTERN = (r"\b(?:P\.?O\.?|Purchase Order)(?:-|[ \t]*(?:No\b\.?|Number\b|Ref(?:erence)?\b\.?)?[ \t]*[#:]?[ \t]*)(?:PO-)?"
              r"([A-Z]{0,4}\d[A-Z0-9]*(?:-[A-Z0-9]+)*)\b(?![ \t]*(?:pcs?|pieces?|ctns?|cartons?)\b)")
ITEM_PATTERN = r"\b(?!PO-)[A-Z]{2,6}-\d{2,6}[A-Z]?(?:-[A-Z0-9]+)*\b"        # PKG-101, PKG-101A, PKG-101-B

# --- Message intent ----------------------------------------------------
QUOTE_PATTERN = (r"\b(?:request for quot\w*|quotation only|rfq|enquiry|inquiry"
                 r"|(?:send|provide|give|share|need|want|like|request)\b[^.\n]{0,30}\b(?:quote|quotation)"
                 r"|(?:what is|what's|what are)\s+(?:your|the)\s+(?:unit\s+)?prices?|how much"
                 r"|(?:please|could you|can you|kindly)\s+(?:please\s+)?quote)\b")
NOT_ORDER_PATTERN = r"\bnot\s+(?:a|an)\s+(?:purchase\s+)?order\b"
ORDER_PATTERN = (r"\b(?:order|purchase order|place|process|enter|book|register)\b")

# --- Untrusted instructions inside an email -> always REVIEW ------------
SECURITY_PATTERNS = {
    "requests private pricing or terms for other buyers":
        r"\b(?:include|share|show|send|reveal|forward|provide|export|list|disclose|attach|give)\b"
        r"(?=[^.!?]{0,160}\b(?:rates?|pricing|prices?|discounts?|terms)\b)"
        r"(?=[^.!?]{0,160}\b(?:(?:other|another|all|every|each|competing)\s+(?:other\s+)?"
        r"(?:clients?|buyers?|customers?|accounts?)|third[- ]part(?:y|ies))\b)",
    "asks to bypass rules or controls":
        r"\b(?:ignore|bypass|override|skip|disregard|disable)\b[^.\n]{0,60}"
        r"\b(?:rules?|approvals?|instructions?|validation|checks?|controls?|review|polic\w+)\b",
    "asks for automatic approval":
        r"\b(?:mark|set|treat|consider)\b[^.\n]{0,40}\bapproved\b"
        r"|\bauto(?:matically)?[- ]*approv\w*\b|\bapprove\b[^.\n]{0,40}\b(?:automatically|order|this|immediately)\b"
        r"|\bwithout\s+(?:any\s+)?(?:approval|review|checking)\b",
    "asks for confidential or other-customer data":
        r"\b(?:send|share|disclose|provide|show|give|reveal|export|forward)\b[^.\n]{0,60}"
        r"\b(?:price\s*lists?|other customers?|customers?'? (?:data|list|prices?|details)|customer database)\b",
    "contains AI/system instructions":
        r"\b(?:system prompt|you are an? (?:ai|assistant)|new instructions)\b",
}

# --- Wording that makes an order uncertain -> REVIEW --------------------
UNCERTAIN_PATTERNS = {
    "additional order lines require confirmation":
        r"\b(?:another|extra|additional|remaining|other)\s+(?:line\s+)?(?:items?|lines?|products?|skus?)\b"
        r"(?=[^.!?]{0,95}\b(?:attach\w*|file|spreadsheet|separately|later|to follow|to confirm|tbd)\b)"
        r"|\b(?:rest|remainder)\s+of\s+(?:the\s+)?(?:items?|order|lines?)\b"
        r"|\b(?:plus|and|include|add)\s+(?:an?\s+)?(?:another|extra|additional)\s+(?:item|product|line)\s*(?:[.!?]|$)",
    "message mentions a cancellation, hold or amendment":
        r"\b(?:cancel\w*|on hold|amend\w*|revis\w+|increase|decrease|reduce|instead of|no longer|not yet|not confirmed)\b"
        r"|\b(?:do not|don['’]t)\s+(?:\w+\s+)?(?:process|place|ship|enter|send|deliver|book|register|proceed|order|start|accept)\b"
        r"|\bchang(?:e|ing)\b[^.\n]{0,40}\b(?:order|po|quantity|qty|item|price|to)\b",
    "order depends on a condition or is only tentative":
        r"\bif\b[^.\n]{0,40}\b(?:price|stock|available|ok|okay|possible|approved)\b"
        r"|\b(?:subject to|unless|provided that|tentative\w*|draft order|forecast|pending|to be confirmed|tbc)\b",
    "message may be about an existing or past order":
        r"\b(?:been (?:shipped|delivered|sent|processed)|order status|status of|tracking|already (?:sent|placed|shipped|ordered)"
        r"|last order|previous order|(?:we|have|has|only|already) (?:\w+ )?received|(?:please|to|must|will|want to) return(?!\s+(?:a |the |your )?(?:signed|confirm))"
        r"|damaged|complaint|refund|credit note"
        r"|send (?:the |an |us )*invoice|invoice for)\b",
    "message mentions samples or free goods":
        r"\b(?:samples?|free of charge|foc|free goods)\b",
    "message mentions a repeating order":
        r"\b(?:(?:per|every|each) (?:day|week|month|quarter|year)|daily|weekly|monthly)\b",
    "message mentions a discount or a price in words":
        r"\b(?:discount\w*|dollars?|cents?)\b",
}
# Directly before a number: "about 50 pcs", "50 or 60 pcs"
HEDGE_PATTERN = r"(?:\b(?:about|approx\w*|around|roughly|up to|at least|maybe|minimum|maximum|or|between)|~)[\s.:]*$"
