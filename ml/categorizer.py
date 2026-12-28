from functools import lru_cache
from pathlib import Path
import re
import joblib
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import FeatureUnion, Pipeline

from ml.data.generate_dataset import build_dataset

ARTIFACTS_DIR = Path(__file__).resolve().parent / "artifacts"
MODEL_PATH = ARTIFACTS_DIR / "merchant_categorizer.joblib"

BASELINE_KEYWORDS: dict[str, list[str]] = {
    "food": ["zomato", "swiggy", "dominos", "pizza", "burger", "kfc", "mcdonald", "chai", "tea", "cafe", "coffee", "biryani", "dhaba", "mess", "restaurant"],
    "groceries": ["blinkit", "zepto", "bigbasket", "dmart", "jiomart", "grocery", "kirana", "vegetables", "dairy", "supermarket"],
    "travel": ["uber", "ola", "rapido", "indigo", "irctc", "redbus", "petrol", "fuel", "metro", "bus", "fastag", "makemytrip"],
    "bills": ["jio", "airtel", "vi ", "bsnl", "electricity", "bescom", "power", "gas", "water", "broadband", "recharge"],
    "rent": ["rent", "hostel", "pg ", "landlord", "nobroker", "stanza", "zolo"],
    "shopping": ["amazon", "flipkart", "myntra", "ajio", "meesho", "nykaa", "decathlon", "croma", "zudio", "ikea", "shoe"],
    "entertainment": ["bookmyshow", "pvr", "inox", "steam", "cinema", "concert", "ticket", "movie"],
    "health": ["apollo", "1mg", "pharmeasy", "medplus", "hospital", "clinic", "doctor", "pharmacy", "medical", "lab"],
    "education": ["college", "tuition", "exam", "udemy", "coursera", "books", "library", "bootcamp", "xerox"],
    "subscriptions": ["netflix", "spotify", "youtube premium", "prime", "hotstar", "icloud", "chatgpt", "canva", "gym", "cultfit"],
    "personal": ["salon", "barber", "laundry", "grooming", "spa", "tailor", "beauty"],
    "investments": ["groww", "zerodha", "upstox", "kuvera", "sip", "ppf", "nps", "mutual fund", "gold"],
    "transfers": ["self transfer", "wallet", "sent to", "split", "friend", "roommate"],
    "income": ["stipend", "salary", "payroll", "freelance", "scholarship", "interest", "refund", "cashback", "dividend"],
}


NOISE_TOKENS_RE = re.compile(
    r"\b(?:upi|dr|cr|pvt|ltd|online|store|india|ind|bpl|blr|payments?|transfer|services?|technologies?)\b"
)


def normalize_for_model(text: str) -> str:
    cleaned = (text or "").lower()
    cleaned = re.sub(r"\b\d{6,}\b", " ", cleaned)
    cleaned = re.sub(r"[/\\|_:@.\-]+", " ", cleaned)
    cleaned = NOISE_TOKENS_RE.sub(" ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned


def predict_baseline(text: str, direction: str = "debit") -> str:
    norm = f" {normalize_for_model(text)} "
    for category, keywords in BASELINE_KEYWORDS.items():
        if any(kw in norm for kw in keywords):
            return category
    if direction == "credit":
        return "income"
    return "other"


def build_pipeline() -> Pipeline:
    # Combine word n-grams and character n-grams so truncated UPI narrations still classify well.
    features = FeatureUnion(
        [
            ("word", TfidfVectorizer(ngram_range=(1, 2), min_df=1, sublinear_tf=True)),
            ("char", TfidfVectorizer(analyzer="char_wb", ngram_range=(3, 5), min_df=2, sublinear_tf=True)),
        ]
    )
    clf = LogisticRegression(C=5.0, max_iter=1500, class_weight="balanced")
    return Pipeline([("features", features), ("clf", clf)])


def train_and_save_model(rows: list[dict] | None = None) -> Pipeline:
    if rows is None:
        rows = build_dataset(samples_per_category=100, seed=42)
    X = [normalize_for_model(r["text"]) for r in rows]
    y = [r["category"] for r in rows]
    pipeline = build_pipeline()
    pipeline.fit(X, y)
    ARTIFACTS_DIR.mkdir(parents=True, exist_ok=True)
    joblib.dump(pipeline, MODEL_PATH)
    load_model.cache_clear()
    return pipeline


@lru_cache(maxsize=1)
def load_model() -> Pipeline:
    if MODEL_PATH.exists():
        return joblib.load(MODEL_PATH)
    return train_and_save_model()


def predict_category(
    merchant_clean: str,
    merchant_raw: str = "",
    vpa: str = "",
    direction: str = "debit",
    min_confidence: float = 0.42,
) -> tuple[str, float, str]:
    """Return (category_slug, confidence, method) where method is 'ml' or 'rule'."""
    raw_combined = f"{merchant_clean} {merchant_raw} {vpa}".strip()
    combined = normalize_for_model(raw_combined)
    if not combined:
        return ("income" if direction == "credit" else "other"), 0.0, "rule"

    model = load_model()
    probs = model.predict_proba([combined])[0]
    best_idx = int(probs.argmax())
    best_label = str(model.classes_[best_idx])
    confidence = float(probs[best_idx])

    if confidence >= min_confidence:
        # Avoid classifying plain debits as income on ambiguous strings.
        if direction == "debit" and best_label == "income":
            fallback = predict_baseline(raw_combined, direction=direction)
            return fallback, round(confidence, 4), "rule"
        return best_label, round(confidence, 4), "ml"

    fallback = predict_baseline(raw_combined, direction=direction)
    return fallback, round(confidence, 4), "rule"
