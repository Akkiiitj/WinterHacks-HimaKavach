"""Versioned deterministic scoring weights, thresholds, and domain constants.

All weights and thresholds are transparent V1 engineering heuristics,
not empirically calibrated fraud probabilities.
"""

RISK_RULES_VERSION = "v1.1.0"

# Component weights (sum = 1.00).
# Identity is split so V1 without PSP bank-KYC integration does not
# permanently zero-out all identity coverage.
SIGNAL_WEIGHTS: dict[str, float] = {
    "public_entity_linkage": 0.15,
    "psp_bank_kyc": 0.10,
    "governance": 0.20,
    "payment_consistency": 0.20,
    "web_domain": 0.15,
    "campaign_proof": 0.10,
    "adverse_media": 0.10,
}

# Risk score bands (R in [0.0, 1.0])
RISK_LOW_UPPER = 0.30
RISK_HIGH_LOWER = 0.65

# Coverage score bands (Cov in [0.0, 1.0])
COVERAGE_INSUFFICIENT_UPPER = 0.40
COVERAGE_HIGH_LOWER = 0.65

# Domain ownership corroboration thresholds
DOMAIN_ESTABLISHED_AGE_DAYS = 180
DOMAIN_LOOKALIKE_AGE_DAYS = 60
DOMAIN_FRESH_AGE_DAYS = 14

# Identity similarity thresholds (0.0 to 1.0)
IDENTITY_HIGH_MATCH_THRESHOLD = 0.82
IDENTITY_MODERATE_MATCH_THRESHOLD = 0.65
IDENTITY_MIN_COMPOUND_LEN = 4
IDENTITY_AMBIGUITY_MARGIN = 0.06

# Indian charity/legal suffixes stripped ONLY in comparison form
LEGAL_ENTITY_SUFFIXES: tuple[str, ...] = (
    "charitable",
    "foundation",
    "organisation",
    "organization",
    "trust",
    "society",
    "samiti",
    "sangathan",
    "seva",
    "sanstha",
    "sansthan",
    "welfare",
    "mission",
    "relief",
    "india",
    "ngo",
    "registered",
    "regd",
)

# Ordered longest-first for bounded compound-word segmentation on unspaced strings
COMPOUND_AFFIX_VOCAB: tuple[str, ...] = (
    "organisation",
    "organization",
    "foundation",
    "charitable",
    "donations",
    "donation",
    "payments",
    "payment",
    "orphaned",
    "official",
    "campaign",
    "sangathan",
    "welfare",
    "charity",
    "support",
    "helping",
    "society",
    "sansthan",
    "sanstha",
    "mission",
    "relief",
    "samiti",
    "donate",
    "trust",
    "needy",
    "india",
    "seva",
    "home",
    "help",
    "fund",
    "care",
    "for",
    "the",
    "and",
    "ngo",
    "upi",
    "pay",
    "of",
)

# Generic words that MUST NOT independently produce entity matches
GENERIC_NON_DISTINCTIVE_WORDS: frozenset[str] = frozenset(COMPOUND_AFFIX_VOCAB) | frozenset(
    {
        "blanket",
        "winter",
        "drive",
        "neighborhood",
        "community",
        "local",
        "center",
        "centre",
        "registered",
        "regd",
        "group",
        "team",
    }
)

# Social & aggregator hosts excluded from candidate official org domains
AGGREGATOR_AND_SOCIAL_HOSTS: frozenset[str] = frozenset(
    {
        "facebook.com",
        "www.facebook.com",
        "m.facebook.com",
        "instagram.com",
        "www.instagram.com",
        "twitter.com",
        "x.com",
        "linkedin.com",
        "www.linkedin.com",
        "youtube.com",
        "www.youtube.com",
        "youtu.be",
        "ngodarpan.gov.in",
        "justdial.com",
        "www.justdial.com",
        "indiamart.com",
        "ketto.org",
        "www.ketto.org",
        "milaap.org",
        "www.milaap.org",
        "giveindia.org",
        "www.giveindia.org",
        "wikipedia.org",
        "en.wikipedia.org",
        "guidestarindia.org",
        "csrbox.org",
        "rocketreach.co",
        "zaubacorp.com",
        "tofler.in",
        "zoominfo.com",
        "ambitionbox.com",
        "quora.com",
        "reddit.com",
        "medium.com",
    }
)
