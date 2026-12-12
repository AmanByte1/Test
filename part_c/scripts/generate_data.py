"""Grow the 4 sample orders in data/orders.csv to ~1000 realistic rows.

Deterministic (seeded) so re-runs produce the same data. Keeps the original
sample rows untouched and appends generated ones. Also adds a handful of extra
tickets so the flags/replies views have realistic data.
"""

import csv
import os
import random
from datetime import datetime, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, "..", "data")
ORDERS_CSV = os.path.join(DATA, "orders.csv")
TICKETS_CSV = os.path.join(DATA, "tickets.csv")

TARGET_ORDERS = 1000
rng = random.Random(20261126)

FIRST_NAMES = ["Asha", "Rohit", "Meera", "Arjun", "Priya", "Vikram", "Sneha",
               "Karan", "Ananya", "Rohan", "Ishita", "Dev", "Kavya", "Aditya",
               "Nisha", "Rahul", "Pooja", "Siddharth", "Tanvi", "Manish",
               "Riya", "Amit", "Shreya", "Nikhil", "Divya", "Kunal", "Madhavi"]
LAST_INITIALS = "ABCDEFGHJKLMNPRSTW"

# pincode -> city (major Indian cities)
CITIES = [
    ("560034", "Bengaluru"), ("400050", "Mumbai"), ("110017", "Delhi"),
    ("700001", "Kolkata"), ("600001", "Chennai"), ("500001", "Hyderabad"),
    ("411001", "Pune"), ("380001", "Ahmedabad"), ("302001", "Jaipur"),
    ("226001", "Lucknow"), ("462001", "Bhopal"), ("160001", "Chandigarh"),
    ("395001", "Surat"), ("682001", "Kochi"), ("751001", "Bhubaneswar"),
]

PRODUCTS = [
    ("Cold Brew 6-pack", 540, 0.45),
    ("Hazelnut Cold Brew 6-pack", 599, 0.20),
    ("Beans 250g", 399, 0.15),
    ("Instant Coffee", 299, 0.20),
]

STATUSES = ["delivered", "delivered", "delivered", "delivered", "delivered",
            "delivered", "shipped", "shipped", "packed", "packed",
            "out_for_delivery", "returned", "cancelled"]

COURIERS = {
    "delivered": ["Delhivery", "BlueDart", "DTDC", "EcomExpress", "Shadowfax"],
    "shipped": ["Delhivery", "BlueDart", "DTDC", "EcomExpress"],
    "out_for_delivery": ["Delhivery", "BlueDart", "DTDC", "Shadowfax"],
    "packed": [None],
    "returned": ["Delhivery", "BlueDart"],
    "cancelled": [None],
}
AWB_PREFIX = {"Delhivery": "DL", "BlueDart": "BD", "DTDC": "DT",
              "EcomExpress": "EC", "Shadowfax": "SF"}

TICKET_MESSAGES = [
    "where is my order??", "my order hasn't arrived", "order status please",
    "kab tak milega order?", "package not delivered yet", "tracking not updating",
    "I want a refund", "order is late", "help, my shipment is stuck",
    "did you ship my order?", "order kab aayega?", "no update since 3 days",
]
TICKET_CHANNELS = ["whatsapp", "email", "instagram", "website-chat"]


def awb_for(courier):
    if not courier:
        return ""
    return f"{AWB_PREFIX[courier]}{rng.randint(100000, 999999)}"


def gen_order(order_num):
    name = f"{rng.choice(FIRST_NAMES)} {rng.choice(LAST_INITIALS)}"
    phone = f"98765{rng.randint(10000, 99999)}"
    pincode, _city = rng.choice(CITIES)
    # created_at: spread over last 75 days, biased recent.
    # NOTE: must be relative to REAL today — the stale-shipment flag compares
    # against datetime.now(), so hardcoded dates would all look ancient.
    days_ago = int(rng.expovariate(1 / 25))
    days_ago = min(days_ago, 75)
    created = datetime.now() - timedelta(days=days_ago,
                                              hours=rng.randint(0, 23),
                                              minutes=rng.randint(0, 59))
    # Status must correlate with age — a 60-day-old order can't still be "packed".
    # This keeps "stale shipment" flags realistic (~a few % of orders) instead of 20%+.
    if days_ago > 21:
        status = rng.choices(["delivered", "returned", "cancelled"],
                             weights=[93, 5, 2])[0]
    elif days_ago > 10:
        status = rng.choices(["delivered", "shipped", "out_for_delivery",
                              "returned", "cancelled"],
                             weights=[90, 4, 3, 2, 1])[0]
    elif days_ago > 4:
        status = rng.choices(["delivered", "shipped", "out_for_delivery",
                              "packed", "returned"],
                             weights=[55, 20, 15, 5, 5])[0]
    else:
        status = rng.choices(["packed", "shipped", "out_for_delivery",
                              "delivered", "cancelled"],
                             weights=[35, 25, 20, 15, 5])[0]
    courier = rng.choice(COURIERS[status])
    # 1-2 items per order
    n_items = 1 if rng.random() < 0.7 else 2
    items, total = [], 0
    for _ in range(n_items):
        pname, price, _ = rng.choice(PRODUCTS)
        qty = rng.choice([1, 1, 1, 2, 3])
        items.append(f"{pname} x{qty}")
        total += price * qty
    return {
        "order_id": f"DB{order_num}",
        "customer_phone": phone,
        "customer_name": name,
        "created_at": created.strftime("%Y-%m-%dT%H:%M:%S"),
        "status": status,
        "courier": courier or "",
        "awb": awb_for(courier),
        "pincode": pincode,
        "items": ", ".join(items),
        "total": total,
    }


def main():
    with open(ORDERS_CSV, newline="", encoding="utf-8") as f:
        orders = list(csv.DictReader(f))
    existing_ids = {o["order_id"] for o in orders}
    max_num = max(int(o["order_id"][2:]) for o in orders)

    phones = {o["customer_phone"] for o in orders}
    while len(orders) < TARGET_ORDERS:
        max_num += 1
        o = gen_order(max_num)
        if o["order_id"] in existing_ids:
            continue
        orders.append(o)
        phones.add(o["customer_phone"])

    fieldnames = ["order_id", "customer_phone", "customer_name", "created_at",
                  "status", "courier", "awb", "pincode", "items", "total"]
    with open(ORDERS_CSV, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fieldnames)
        w.writeheader()
        w.writerows(orders)

    # Extra tickets for a handful of customers (keeps the 2 samples).
    with open(TICKETS_CSV, newline="", encoding="utf-8") as f:
        tickets = list(csv.DictReader(f))
    existing_tickets = {t["ticket_id"] for t in tickets}
    phone_list = sorted(phones)
    next_tid = max(int(t["ticket_id"][1:]) for t in tickets) + 1
    # ~3% of customers have an open ticket; ~40% of new tickets deliberately
    # reuse an already-ticketed phone so the ">1 open ticket" flag has data.
    n_new = max(10, int(len(phone_list) * 0.03))
    ticketed_phones = [t["customer_phone"] for t in tickets]
    for _ in range(n_new):
        tid = f"T{next_tid}"
        next_tid += 1
        if tid in existing_tickets:
            continue
        created = datetime.now() - timedelta(
            days=rng.randint(0, 10), hours=rng.randint(0, 23), minutes=rng.randint(0, 59))
        if ticketed_phones and rng.random() < 0.4:
            phone = rng.choice(ticketed_phones)
        else:
            phone = rng.choice(phone_list)
        ticketed_phones.append(phone)
        tickets.append({
            "ticket_id": tid,
            "customer_phone": phone,
            "created_at": created.strftime("%Y-%m-%dT%H:%M:%S"),
            "channel": rng.choice(TICKET_CHANNELS),
            "message": rng.choice(TICKET_MESSAGES),
            "status": "open",
        })
    with open(TICKETS_CSV, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["ticket_id", "customer_phone",
                                          "created_at", "channel", "message", "status"])
        w.writeheader()
        w.writerows(tickets)

    print(f"orders.csv: {len(orders)} rows")
    print(f"tickets.csv: {len(tickets)} rows")


if __name__ == "__main__":
    main()
