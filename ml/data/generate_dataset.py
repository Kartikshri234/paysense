"""Generate realistic Indian UPI narrations for training and benchmarking the categorizer."""

import random

# Each category maps to (canonical merchant templates, realistic VPA handles).
CATEGORY_SEEDS: dict[str, tuple[list[str], list[str]]] = {
    "food": (
        [
            "Zomato Online", "ZOMAT FOOD", "Swiggy Instamart Cafe", "SWIGGY BANGALORE",
            "Dominos Pizza", "Burger King India", "KFC Restaurant", "McDonalds Drive",
            "Subway Foods", "Chai Point", "Sharma Chai Stall", "Gupta Tea Corner",
            "Starbucks Coffee", "Bikanervala Sweets", "Haldiram Snacks", "Cafe Coffee Day",
            "Biryani Blues", "Behrouz Biryani", "Faasos Wraps", "Ovenstory Pizza",
            "Local Dhaba Tiffin", "Annapurna Mess Meals", "Udupi Darshini", "Chaat Bhandar",
            "Pizza Hut Delivery", "La Pinoz Pizza", "Third Wave Coffee", "Barbeque Nation",
        ],
        ["zomato@paytm", "swiggy@icici", "dominos@hdfcbank", "chai@ybl", "tiffin@okaxis", "cafe@ibl"],
    ),
    "groceries": (
        [
            "Blinkit Groceries", "Zepto Now", "BigBasket Daily", "DMart Avenue Supermart",
            "Reliance Smart Bazaar", "JioMart Grocery", "Swiggy Instamart", "More Supermarket",
            "Spencers Retail", "Mother Dairy Booth", "Fresh Vegetables Mart", "Kirana General Store",
            "Patel Provision Store", "Aggarwal Supermarket", "Milkbasket Subscription", "Natures Basket",
            "Fresh Milk Paneer", "Subzi Mandi Local", "Grain Flour Depot", "Organic Fruits Corner",
        ],
        ["blinkit@ybl", "zepto@axl", "dmart@okhdfcbank", "kirana@paytm", "sabzi@ybl", "bigbasket@icici"],
    ),
    "travel": (
        [
            "Uber India Systems", "Ola Cabs Ani", "Rapido Bike Taxi", "IndiGo Airlines",
            "IRCTC Rail Ticket", "RedBus Booking", "Indian Oil Petrol Pump", "HPCL Fuel Station",
            "Bharat Petroleum", "Delhi Metro Rail", "Bhopal City Bus", "Fastag Toll Recharge",
            "MakeMyTrip Flights", "Goibibo Hotels", "Namma Yatri Auto", "BluSmart Mobility",
            "Auto Rickshaw Fare", "Cab Ride Airport", "Parking Plaza Fee", "Fuel Station Shell",
        ],
        ["uber@okaxis", "ola@icici", "rapido@ybl", "irctc@sbi", "petrol@paytm", "fastag@hdfcbank"],
    ),
    "bills": (
        [
            "Jio Prepaid Recharge", "Airtel Broadband Fiber", "Vi Mobile Postpaid", "BSNL Landline",
            "MPMKVVCL Electricity Bill", "BESCOM Power Utility", "Tata Power DDL", "Adani Gas Bill",
            "Municipal Water Charge", "ACT Fibernet Broadband", "Indane Gas Cylinder", "HP Gas Booking",
            "DTH Tata Play Recharge", "Credit Card Bill Auto", "Society Maintenance Fee", "Mobile Recharge UPI",
        ],
        ["jio@axl", "airtel@ybl", "bescom@sbi", "tatapower@icici", "gasbill@paytm", "bbps@hdfcbank"],
    ),
    "rent": (
        [
            "Shri Ram Hostel Rent", "PG Accommodation Monthly", "Flat Rent Owner", "NoBroker Rent Pay",
            "House Rent Deposit", "CoLiving Stanza Living", "Zolo Scholar Rent", "Room Rent Transfer",
            "Apartment Lease Monthly", "Landlord Rent Payment", "Hostel Warden Fee", "Tenant Monthly Rent",
        ],
        ["landlord@okhdfcbank", "nobroker@icici", "stanza@ybl", "hostel@sbi", "pgrent@axl"],
    ),
    "shopping": (
        [
            "Amazon Seller Services", "Flipkart Internet", "Myntra Designs", "Ajio Fashion",
            "Meesho Technologies", "Nykaa Fashion", "Decathlon Sports", "Croma Electronics",
            "Reliance Digital Store", "Zudio Apparel", "H&M Retail India", "Westside Trends",
            "Lenskart Eyewear", "Boat Lifestyle Audio", "Apple Store Online", "IKEA Furniture",
            "Local Cloth House", "Footwear Shoe Bazar", "Stationery Gift Shop", "Electronics Hub",
        ],
        ["amazon@apl", "flipkart@axl", "myntra@okicici", "ajio@ybl", "meesho@paytm", "croma@hdfcbank"],
    ),
    "entertainment": (
        [
            "BookMyShow Tickets", "PVR INOX Cinemas", "Steam Games Valve", "PlayStation Network",
            "Eventbrite Pass", "Concert Live Tickets", "Bowling Arcade Mall", "Cinepolis Multiplex",
            "Waterpark Entry Ticket", "Standup Comedy Show", "Museum Entry Fee", "Gaming Zone Cafe",
            "IPL Match Ticket", "Karaoke Lounge Club", "Escape Room Booking", "Amusement Park",
        ],
        ["bookmyshow@icici", "pvr@ybl", "steam@okaxis", "events@paytm", "cinema@ibl"],
    ),
    "health": (
        [
            "Apollo Pharmacy", "1mg Tata Healthcare", "PharmEasy Meds", "MedPlus Mart",
            "Dr Lal PathLabs", "Practo Consultation", "Max Healthcare Hospital", "AIIMS OPD Fee",
            "Dental Care Clinic", "City Medical Store", "Diagnostic Blood Test", "Physiotherapy Clinic",
            "Eye Care Opticals", "Healthians Lab Test", "Wellness Forever Chemist", "Clinic Doctor Fee",
        ],
        ["apollo@hdfcbank", "tata1mg@okicici", "pharmeasy@ybl", "medplus@paytm", "clinic@sbi"],
    ),
    "education": (
        [
            "College Tuition Fee", "NRI Institute Exam Fee", "Udemy Courses", "Coursera Learning",
            "Amazon Books Kindle", "Unacademy Plus", "PhysicsWallah Batch", "Photocopy Print Shop",
            "Library Fine Deposit", "AWS Certification Exam", "GitHub Pro Student", "Crossword Bookstore",
            "Notebook Stationery Mart", "Coding Bootcamp Fee", "Semester Registration", "Gate Coaching Fee",
        ],
        ["college@sbi", "udemy@okaxis", "coursera@icici", "books@ybl", "xerox@paytm"],
    ),
    "subscriptions": (
        [
            "Netflix India Autopay", "Spotify Premium Plan", "YouTube Premium Google", "Amazon Prime Membership",
            "Disney Hotstar VIP", "Apple iCloud Storage", "Google One Storage", "ChatGPT OpenAI Sub",
            "SonyLIV Monthly", "Notion Plus Plan", "Canva Pro Subscription", "LinkedIn Premium",
            "Zee5 Annual Plan", "Gym Cultfit Membership", "JioCinema Premium", "Medium Membership",
        ],
        ["netflix@icici", "spotify@ybl", "googleplay@okaxis", "prime@apl", "cultfit@axl"],
    ),
    "personal": (
        [
            "Barber Salon Haircut", "Urban Company Grooming", "Lakme Salon Spa", "Dry Cleaners Laundry",
            "Local Laundry Ironing", "Cosmetics Beauty Store", "Skincare Nykaa Beauty", "Fitness Protein Shop",
            "Tailor Alteration Shop", "Shoe Repair Cobbler", "Lookz Hair Studio", "Wellness Spa Center",
        ],
        ["salon@ybl", "urbancompany@icici", "laundry@paytm", "beauty@axl", "tailor@okaxis"],
    ),
    "investments": (
        [
            "Groww Mutual Fund SIP", "Zerodha Broking Coin", "Upstox Equity Trade", "Kuvera SIP Auto",
            "PPF Deposit SBI", "NPS Pension Contribution", "ET Money Mutual Fund", "INDmoney US Stocks",
            "HDFC Midcap SIP", "Angel One Securities", "Recurring Deposit Bank", "Digital Gold Jar",
        ],
        ["groww@icici", "zerodha@hdfcbank", "kuvera@okaxis", "sip@sbi", "indmoney@ybl"],
    ),
    "transfers": (
        [
            "Self Transfer Own Acct", "PhonePe Wallet Topup", "Transfer to Friend Split", "UPI Split Dinner",
            "Sent to Rahul Kumar", "Sent to Priya Verma", "Sent to Amit Sharma", "Family Home Support",
            "Roommate Share Transfer", "Wallet Load Paytm", "Pocket Transfer Mom", "Dad Support Transfer",
        ],
        ["rahul.k@ybl", "priya.v@okicici", "amit98@ibl", "self@hdfcbank", "mom@sbi"],
    ),
    "income": (
        [
            "Monthly Stipend Credit", "Salary Payroll NEFT", "Freelance Client Payment", "Internship Payout",
            "Scholarship Credit DBT", "Interest Paid Savings", "Pocket Money Dad Credit", "Cashback Reward UPI",
            "Dividend Credit Equity", "Refund Order Reversal", "Consulting Invoice Paid", "Bonus Credit HR",
        ],
        ["payroll@hdfcbank", "stipend@icici", "client@okaxis", "scholarship@sbi", "rewards@ybl"],
    ),
    "other": (
        [
            "Misc General Payment", "Society Donation Fund", "Charity NGO Help", "Courier Speed Post",
            "Hardware Tools Shop", "Key Maker Service", "Photo Studio Print", "Stamp Paper Notary",
            "Pet Care Supplies", "Flower Bouquet Shop", "Festival Puja Items", "Tailored Service Fee",
        ],
        ["misc@ybl", "courier@paytm", "ngo@sbi", "service@okaxis", "shop42@ibl"],
    ),
}

BANKS = ["HDFC", "ICIC", "SBIN", "UTIB", "KKBK", "YESB"]


def _mutate_name(name: str, rng: random.Random) -> str:
    """Apply truncation, UPI narration wrapping, and casing noise like real bank exports."""
    style = rng.choice(["clean", "upi_wrap", "truncated", "upper", "suffix"])
    text = name
    if style == "truncated":
        tokens = text.split()
        text = " ".join(t[: max(4, len(t) - rng.randint(1, 2))] for t in tokens[:2])
    elif style == "upper":
        text = text.upper()
    elif style == "suffix":
        text = f"{text} {rng.choice(['PVT LTD', 'INDIA', 'BPL', 'IND', 'BLR', 'STORE', 'ONLINE'])}"
    elif style == "upi_wrap":
        bank = rng.choice(BANKS)
        ref = rng.randint(400000000000, 699999999999)
        compact = text.replace(" ", "").upper()[:14]
        text = f"UPI/{ref}/DR/{compact}/{bank}"
    return text


def build_dataset(samples_per_category: int = 80, seed: int = 42) -> list[dict]:
    """Return synthetic (text, category, is_unseen_merchant_group) rows."""
    rng = random.Random(seed)
    rows: list[dict] = []

    for category, (templates, vpas) in CATEGORY_SEEDS.items():
        # Hold out ~25% of canonical merchant templates to measure generalization to unseen merchants.
        shuffled = list(templates)
        rng.shuffle(shuffled)
        split_idx = max(2, int(len(shuffled) * 0.75))
        train_templates = shuffled[:split_idx]
        unseen_templates = shuffled[split_idx:]

        for i in range(samples_per_category):
            is_unseen = i % 4 == 0 and bool(unseen_templates)
            base_name = rng.choice(unseen_templates if is_unseen else train_templates)
            noisy_text = _mutate_name(base_name, rng)
            include_vpa = rng.random() < 0.45
            vpa = rng.choice(vpas) if include_vpa else ""
            # Slightly obscure VPA on unseen samples so the model learns text structure too.
            if is_unseen and rng.random() < 0.65:
                vpa = f"mer{rng.randint(10, 999)}@{rng.choice(['ybl', 'okaxis', 'icici', 'paytm'])}"
            combined = f"{noisy_text} {vpa}".strip()
            direction = "credit" if category == "income" else "debit"
            rows.append(
                {
                    "text": combined,
                    "merchant_base": base_name,
                    "direction": direction,
                    "category": category,
                    "split": "test_unseen" if is_unseen else "train_pool",
                }
            )
    rng.shuffle(rows)
    return rows


if __name__ == "__main__":
    data = build_dataset()
    print(f"Generated {len(data)} synthetic Indian UPI rows across {len(CATEGORY_SEEDS)} categories.")
