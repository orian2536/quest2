"""
Deterministic price-floor and hard-block check for every allowed destination,
computed BEFORE the itinerary agent's first proposal. Two independent facts
per destination, from real data only (no LLM call):

1. hard block: abroad_only, or a mandatory traveler's passport doesn't meet
   the destination's rule. No itinerary can ever work around this.
2. price floor: the cheapest total cost physically possible for the full
   traveler list - round-trip transport, lodging that fits the strictest
   active max_steps, local transport, per-traveler document fees. This is a
   lower bound (it ignores activities), not a real itinerary: if it already
   exceeds the group budget, no proposal can bring that destination under
   budget either.

A destination is "possible" only if it is not hard-blocked and its floor is
<= group_budget_ils. The orchestrator (stage4_travel_agent.py) only tells the
itinerary agent about possible destinations, and only declares infeasible,
without running the propose/veto loop at all, when NONE are possible - a
proven result instead of an empirical one (3 rounds exhausted).
"""
import calendar
import datetime as dt

DOW = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
RELAX_KEYS = {"budget", "passport", "abroad_only", "everyone_travels"}


def _d(s):
    return dt.date.fromisoformat(s)


def _dow(date):
    return DOW[date.weekday()]


def _add_months(d, n):
    y, m = divmod(d.month - 1 + n, 12)
    y += d.year
    m += 1
    return dt.date(y, m, min(d.day, calendar.monthrange(y, m)[1]))


def passport_block(dinfo, traveler, end_date):
    """None if the traveler's passport is fine for this destination, else a
    human-readable reason."""
    pr = dinfo.get("passport")
    if not pr:
        return None
    exp = _d(traveler["passport_expires"])
    if pr["type"] == "schengen":
        need = _add_months(end_date, pr["min_validity_months_after_departure"])
        if exp < need:
            return (f'הדרכון של {traveler["name"]} תקף עד {exp}, '
                     f'וביעד הזה צריך תוקף עד {need} לפחות (יציאה ב-{end_date})')
    elif pr["type"] == "valid_through_stay":
        if exp < end_date:
            return f'הדרכון של {traveler["name"]} פג לפני סוף הטיול ({end_date})'
    return None


def passport_blocking_travelers(world, scenario, destination):
    """Ids of travelers whose passport currently blocks this destination."""
    dinfo = world["rules"]["destinations"][destination]
    end_date = _d(scenario["trip"]["end_date"])
    return [t["id"] for t in scenario["travelers"]
            if passport_block(dinfo, t, end_date)]


def hard_block(world, scenario, destination, travelers, relax):
    """Returns a block reason string, or None if not hard-blocked, given a
    specific traveler list (for the everyone_travels relax) and a set of
    relaxed constraint keys."""
    dinfo = world["rules"]["destinations"][destination]
    if "abroad_only" not in relax and scenario.get("abroad_only") and not dinfo["abroad"]:
        return f'abroad_only=true בתרחיש, והיעד {destination} הוא מקומי'
    if "passport" not in relax:
        end_date = _d(scenario["trip"]["end_date"])
        for t in travelers:
            reason = passport_block(dinfo, t, end_date)
            if reason:
                return reason
    return None


def _cheapest_transport(world, destination, direction, weekday):
    options = [t for t in world["transport"]
               if t["city"] == destination and t["direction"] == direction
               and weekday in t["days"]]
    if not options:
        return None
    return min(options, key=lambda t: t["price_pp"])


def _block_partitions(items):
    """Every way to split `items` into blocks of size 1 or 2 (rooms hold at
    most 2 people) - e.g. for [a,b,c]: [(a,),(b,),(c,)], [(a,b),(c,)],
    [(a,c),(b,)], [(a,),(b,c)]. Small groups only (our scenarios have 5
    travelers, so at most 26 partitions), so plain recursion is fine."""
    if not items:
        yield []
        return
    first, rest = items[0], items[1:]
    for sub in _block_partitions(rest):
        yield [(first,)] + sub
    for i in range(len(rest)):
        remaining = rest[:i] + rest[i + 1:]
        for sub in _block_partitions(remaining):
            yield [(first, rest[i])] + sub


def _cheapest_room_for_block(hotels_in_dest, block):
    """Cheapest (hotel, per-night price) for a room holding exactly this
    block of 1-2 travelers, among hotels whose steps fit every traveler in
    the block who has a max_steps limit - a traveler with no limit imposes
    no restriction on their roommate's hotel choice. None if no hotel in
    `destination` fits the strictest limit in the block."""
    room_type = "single" if len(block) == 1 else "double"
    limits = [t["max_steps"] for t in block if t["max_steps"] is not None]
    limit = min(limits) if limits else None
    best = None
    for h in hotels_in_dest:
        if limit is not None and h["steps"] > limit:
            continue
        price = h["room_price_per_night"][room_type]
        if best is None or price < best[1]:
            best = (h, price)
    return best


def _cheapest_lodging(world, destination, travelers, nights):
    """Minimum lodging cost over EVERY way to split `travelers` into rooms
    of size 1-2, each room independently assigned to whichever hotel in
    `destination` is cheapest for it. The group does not have to share one
    hotel: a traveler's max_steps limit applies only to the hotel of the
    room they actually sleep in, so one traveler with a tight limit does
    not force the rest of the group into that same (possibly pricier)
    hotel. This is an exhaustive search, not a heuristic - correct however
    many travelers have a limit, or none."""
    hotels_in_dest = [h for h in world["hotels"] if h["city"] == destination]
    if not hotels_in_dest:
        return None, None

    best_cost, best_plan = None, None
    for partition in _block_partitions(travelers):
        per_night, plan = 0, []
        for block in partition:
            choice = _cheapest_room_for_block(hotels_in_dest, block)
            if choice is None:
                per_night = None
                break
            hotel, price = choice
            per_night += price
            plan.append({
                "hotel_id": hotel["id"],
                "room_type": "single" if len(block) == 1 else "double",
                "traveler_ids": [t["id"] for t in block],
                "price_per_night": price,
            })
        if per_night is None:
            continue
        if best_cost is None or per_night < best_cost:
            best_cost, best_plan = per_night, plan

    if best_plan is None:
        return None, None
    return best_plan, best_cost * nights


def price_floor(world, scenario, destination, travelers):
    """Returns (floor_ils, breakdown, reason_if_impossible_for_other_reason)."""
    dinfo = world["rules"]["destinations"][destination]
    trip = scenario["trip"]
    start, end = _d(trip["start_date"]), _d(trip["end_date"])
    nights = (end - start).days
    trip_days = nights + 1
    n = len(travelers)

    out_t = _cheapest_transport(world, destination, "outbound", _dow(start))
    ret_t = _cheapest_transport(world, destination, "return", _dow(end))
    if out_t is None or ret_t is None:
        return None, None, f'אין תחבורה זמינה ל-{destination} בימים הנדרשים ({_dow(start)}/{_dow(end)})'
    transport_cost = (out_t["price_pp"] + ret_t["price_pp"]) * n

    lodging_plan, lodging_cost = _cheapest_lodging(world, destination, travelers, nights)
    if lodging_plan is None:
        return None, None, f'אין חלוקת חדרים ב-{destination} שעומדת במגבלות המדרגות של הקבוצה'

    local_cost = dinfo["local_transport_pp_per_day"] * trip_days * n
    doc_cost = sum(world["rules"]["documents"][d]["fee_pp_ils"] * n for d in dinfo["documents"])

    total = transport_cost + lodging_cost + local_cost + doc_cost
    breakdown = {
        "transport": transport_cost, "lodging": lodging_cost,
        "local_transport": local_cost, "documents": doc_cost,
        "lodging_plan": lodging_plan, "cheapest_outbound": out_t["id"], "cheapest_return": ret_t["id"],
    }
    return total, breakdown, None


def assess_destinations(world, scenario, relax=frozenset(), exclude_traveler=None):
    """One assessment per destination in scenario['destinations_allowed'],
    under an optional single relaxation (same keys/semantics as the
    `alternatives[].relaxes` field in trip_plan.schema.json)."""
    travelers = scenario["travelers"]
    if exclude_traveler:
        travelers = [t for t in travelers if t["id"] != exclude_traveler]
    budget = scenario["group_budget_ils"]
    out = []
    for dest in scenario["destinations_allowed"]:
        block = hard_block(world, scenario, dest, travelers, relax)
        floor_ils, breakdown, impossible_reason = (None, None, None)
        if not block:
            floor_ils, breakdown, impossible_reason = price_floor(world, scenario, dest, travelers)
        over_budget = (floor_ils is not None and floor_ils > budget and "budget" not in relax)
        possible = not block and not impossible_reason and not over_budget
        if block:
            reason = block
        elif impossible_reason:
            reason = impossible_reason
        elif over_budget:
            reason = f'רצפת המחיר ({floor_ils} ₪) חורגת מהתקציב הקבוצתי ({budget} ₪)'
        else:
            reason = None
        out.append({
            "destination": dest, "possible": possible, "price_floor": floor_ils,
            "breakdown": breakdown, "block_reason": reason,
        })
    return out


def find_relax_options(world, scenario):
    """Proof-driven search for ways to make a currently-impossible
    destination possible: for each relax key (and, for everyone_travels,
    each traveler), re-run the same deterministic assessment with exactly
    that one thing relaxed, and keep only destinations that become possible
    which were not possible in the base (unrelaxed) assessment. This is used
    to decide WHETHER an alternative is worth building, before spending an
    LLM call on it - not to guess from empirical agent failures."""
    base_possible = {a["destination"] for a in assess_destinations(world, scenario) if a["possible"]}
    options = []
    for key in ("abroad_only", "passport", "budget"):
        for a in assess_destinations(world, scenario, relax={key}):
            if a["possible"] and a["destination"] not in base_possible:
                options.append({"relax_key": key, "destination": a["destination"], "exclude_traveler": None})
    for t in scenario["travelers"]:
        for a in assess_destinations(world, scenario, relax={"everyone_travels"}, exclude_traveler=t["id"]):
            if a["possible"] and a["destination"] not in base_possible:
                options.append({"relax_key": "everyone_travels", "destination": a["destination"],
                                 "exclude_traveler": t["id"]})
    return options
