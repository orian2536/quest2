"""
Deterministic price-floor and hard-block check for every allowed destination,
computed BEFORE the itinerary agent's first proposal. Two independent facts
per destination, from real data only (no LLM call):

1. hard block: abroad_only, or a mandatory traveler's passport doesn't meet
   the destination's rule. No itinerary can ever work around this.
2. price floor: the cheapest total cost physically possible for the full
   traveler list - round-trip transport, lodging that fits the strictest
   active max_steps AND every traveler's own personal_budget_ils (searched
   over every way to split the group into rooms, not just the group's
   cheapest split as a whole - a traveler's own cheapest-possible share can
   still exceed their personal cap even when the group total does not),
   local transport, per-traveler document fees. This is a lower bound (it
   ignores activities), not a real itinerary: if it already exceeds the
   group budget, or no room split leaves every traveler under their own
   cap, no proposal can ever fix that destination either.

A destination NOT ruled out here is one where this module found no hard
block and a floor within every budget/cap it checks - it is NOT a proof
that a real itinerary exists: this module only models money plus two kinds
of hard caps (steps, personal budget), and a real proposal can still fail
for a reason it never modeled (checks.py verifies the rest - schedules,
overlaps, dietary, documents...) and still need real propose/veto/revise
rounds. The only PROOF this module gives is the negative one - a hard
block, or a floor that exceeds a budget/cap, means a real itinerary can
never work (costs only go up from the floor), so a destination it rules
OUT really is impossible. The orchestrator (stage4_travel_agent.py) only
tells the itinerary agent about destinations not ruled out, and only
declares infeasible, without running the propose/veto loop at all, when
EVERY destination has been ruled out this way - a proven impossibility,
not an empirical one (3 rounds exhausted without agreement).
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


def _cheapest_room_for_block(hotels_in_dest, block, nights, fixed_pp, skip_personal_caps):
    """Cheapest (hotel, per-night price) for a room holding exactly this
    block of 1-2 travelers, among hotels whose steps fit every traveler in
    the block who has a max_steps limit - a traveler with no limit imposes
    no restriction on their roommate's hotel choice - AND whose resulting
    full personal cost (fixed_pp, the same for everyone, plus this room's
    share) stays within every occupant's own personal_budget_ils, unless
    `skip_personal_caps` (the "budget" relax). A hotel that is cheapest by
    steps alone can still be personally unaffordable for someone in the
    room - and no itinerary could ever fix that, since price only goes up
    from the floor. None if no hotel in `destination` satisfies both for
    every occupant of the block."""
    room_type = "single" if len(block) == 1 else "double"
    limits = [t["max_steps"] for t in block if t["max_steps"] is not None]
    limit = min(limits) if limits else None
    best = None
    for h in hotels_in_dest:
        if limit is not None and h["steps"] > limit:
            continue
        price = h["room_price_per_night"][room_type]
        if not skip_personal_caps:
            share = (price * nights) / len(block)
            if any(t.get("personal_budget_ils") is not None and fixed_pp + share > t["personal_budget_ils"]
                   for t in block):
                continue
        if best is None or price < best[1]:
            best = (h, price)
    return best


def _cheapest_lodging(world, destination, travelers, nights, fixed_pp, skip_personal_caps):
    """Minimum lodging cost over EVERY way to split `travelers` into rooms
    of size 1-2, each room independently assigned to whichever hotel in
    `destination` is cheapest for it (and personally affordable for every
    occupant - see _cheapest_room_for_block). The group does not have to
    share one hotel: a traveler's max_steps limit applies only to the hotel
    of the room they actually sleep in, so one traveler with a tight limit
    does not force the rest of the group into that same (possibly pricier)
    hotel. This is an exhaustive search over every partition, not a
    heuristic on the group-cheapest split alone - correct however many
    travelers have a steps limit or a personal budget cap, or none."""
    hotels_in_dest = [h for h in world["hotels"] if h["city"] == destination]
    if not hotels_in_dest:
        return None, None

    best_cost, best_plan = None, None
    for partition in _block_partitions(travelers):
        per_night, plan = 0, []
        for block in partition:
            choice = _cheapest_room_for_block(hotels_in_dest, block, nights, fixed_pp, skip_personal_caps)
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


def _best_case_personal_room_cost(hotels_in_dest, traveler, nights):
    """The cheapest total room cost `traveler` could possibly end up paying
    for the whole stay, across every room type and across every possible
    roommate - i.e. assuming the most permissive real roommate (one with no
    steps limit of their own, so the only restriction is the traveler's own
    limit). This is a true lower bound on what ANY partition could ever
    give them: a real roommate's own limit can only keep the same hotel
    options or remove some, never add a cheaper one. None if no hotel fits
    even the traveler's own steps limit at all (a separate, non-budget
    failure)."""
    limit = traveler["max_steps"]
    best = None
    for h in hotels_in_dest:
        if limit is not None and h["steps"] > limit:
            continue
        single_total = h["room_price_per_night"]["single"] * nights
        double_share = (h["room_price_per_night"]["double"] * nights) / 2
        for candidate in (single_total, double_share):
            if best is None or candidate < best:
                best = candidate
    return best


def personal_budget_blocking_travelers(world, scenario, destination, travelers=None):
    """Ids (with amount/cap) of travelers whose own personal_budget_ils can
    NEVER be satisfied at this destination, in ANY room split - computed
    from each traveler's own best-case achievable room cost (see
    _best_case_personal_room_cost), not from the group-cheapest split, so
    this is correct even when the group-optimal arrangement happens to put
    someone else in the room that would have been this traveler's
    cheapest. Returns a list of (traveler_id, name, floor_cost, cap)."""
    travelers = travelers if travelers is not None else scenario["travelers"]
    dinfo = world["rules"]["destinations"][destination]
    trip = scenario["trip"]
    start, end = _d(trip["start_date"]), _d(trip["end_date"])
    nights = (end - start).days
    trip_days = nights + 1
    out_t = _cheapest_transport(world, destination, "outbound", _dow(start))
    ret_t = _cheapest_transport(world, destination, "return", _dow(end))
    if out_t is None or ret_t is None:
        return []
    fixed_pp = (out_t["price_pp"] + ret_t["price_pp"]
                + dinfo["local_transport_pp_per_day"] * trip_days
                + sum(world["rules"]["documents"][d]["fee_pp_ils"] for d in dinfo["documents"]))
    hotels_in_dest = [h for h in world["hotels"] if h["city"] == destination]

    blockers = []
    for t in travelers:
        cap = t.get("personal_budget_ils")
        if cap is None:
            continue
        best_room = _best_case_personal_room_cost(hotels_in_dest, t, nights)
        if best_room is None:
            continue  # a steps failure, not a budget one - price_floor's generic message covers it
        best_total = fixed_pp + best_room
        if best_total > cap:
            blockers.append((t["id"], t["name"], round(best_total), cap))
    return blockers


def price_floor(world, scenario, destination, travelers, relax=frozenset()):
    """Returns (floor_ils, breakdown, reason_if_impossible_for_other_reason).
    `relax` may include "budget" - treated here as "no monetary cap, group
    or personal, blocks this destination" (skips BOTH the personal-budget
    filtering inside the room search AND this function has no group-budget
    check of its own - that comparison is assess_destinations' job)."""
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

    local_cost = dinfo["local_transport_pp_per_day"] * trip_days * n
    doc_cost = sum(world["rules"]["documents"][d]["fee_pp_ils"] * n for d in dinfo["documents"])
    fixed_pp = (out_t["price_pp"] + ret_t["price_pp"]
                + dinfo["local_transport_pp_per_day"] * trip_days
                + sum(world["rules"]["documents"][d]["fee_pp_ils"] for d in dinfo["documents"]))

    skip_personal_caps = "budget" in relax
    lodging_plan, lodging_cost = _cheapest_lodging(world, destination, travelers, nights, fixed_pp,
                                                    skip_personal_caps)
    if lodging_plan is None:
        reasons = []
        if not skip_personal_caps:
            blockers = [(name, amount, cap) for _, name, amount, cap in
                        personal_budget_blocking_travelers(world, scenario, destination, travelers)]
            if blockers:
                parts = [f'{name}: אפילו בחלוקת החדרים הזולה ביותר האפשרית עבורו/ה, העלות האישית היא '
                         f'{amount} ₪ - מעל התקרה האישית שלו/ה ({cap} ₪)' for name, amount, cap in blockers]
                reasons.append("תקרה אישית לא ניתנת לעמידה: " + "; ".join(parts))
                # The personal-cap block above is independent of the group
                # budget - both can be true for the same destination at the
                # same time (e.g. s2's LON: Ran's cap AND the group floor
                # are each, on their own, already unmeetable). Check the
                # group floor too (ignoring personal caps, since that's a
                # separate fact), so a destination blocked both ways is
                # reported both ways, not just by whichever check ran first.
                group_budget = scenario.get("group_budget_ils")
                if group_budget is not None:
                    group_plan, group_lodging_cost = _cheapest_lodging(world, destination, travelers, nights,
                                                                        fixed_pp, skip_personal_caps=True)
                    if group_plan is not None:
                        group_total = transport_cost + group_lodging_cost + local_cost + doc_cost
                        if group_total > group_budget:
                            reasons.append(f'גם התקציב הקבוצתי לא ניתן לעמידה: הרצפה (ללא התחשבות בתקרות '
                                           f'אישיות) היא {round(group_total)} ₪ - מעל התקציב הקבוצתי ({group_budget} ₪)')
        if not reasons:
            reasons.append(f'אין חלוקת חדרים ב-{destination} שעומדת במגבלות המדרגות של הקבוצה')
        return None, None, "; ".join(reasons)

    # Per-traveler personal cost IN THE PLAN FOUND (not necessarily the same
    # as each traveler's own best case) - so callers (e.g. describe_alternative)
    # can show "X would actually cost Y here" without recomputing the split.
    personal_costs = {}
    for entry in lodging_plan:
        share = (entry["price_per_night"] * nights) / len(entry["traveler_ids"])
        for tid in entry["traveler_ids"]:
            personal_costs[tid] = round(fixed_pp + share)

    total = transport_cost + lodging_cost + local_cost + doc_cost
    breakdown = {
        "transport": transport_cost, "lodging": lodging_cost,
        "local_transport": local_cost, "documents": doc_cost,
        "lodging_plan": lodging_plan, "cheapest_outbound": out_t["id"], "cheapest_return": ret_t["id"],
        "personal_costs": personal_costs,
    }
    return total, breakdown, None


def assess_destinations(world, scenario, relax=frozenset(), exclude_traveler=None):
    """One assessment per destination in scenario['destinations_allowed'],
    under an optional single relaxation (same keys/semantics as the
    `alternatives[].relaxes` field in trip_plan.schema.json). `possible`
    here means "not ruled out by this cheap pre-check" (no hard block, no
    group/personal budget floor exceeded) - not a guarantee a real
    itinerary exists; `possible=False` (`block_reason` set) IS a genuine
    proof of impossibility, since nothing here gets cheaper with a real
    proposal."""
    travelers = scenario["travelers"]
    if exclude_traveler:
        travelers = [t for t in travelers if t["id"] != exclude_traveler]
    budget = scenario["group_budget_ils"]
    out = []
    for dest in scenario["destinations_allowed"]:
        block = hard_block(world, scenario, dest, travelers, relax)
        floor_ils, breakdown, impossible_reason = (None, None, None)
        if not block:
            floor_ils, breakdown, impossible_reason = price_floor(world, scenario, dest, travelers, relax=relax)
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
    """Search for ways to make a currently-ruled-out destination no longer
    ruled out: for each relax key (and, for everyone_travels, each
    traveler), re-run the same deterministic assessment with exactly that
    one thing relaxed, and keep only destinations that are no longer ruled
    out and were ruled out in the base (unrelaxed) assessment. This is used
    to decide WHETHER an alternative is worth building, before spending an
    LLM call on it - not to guess from empirical agent failures. Still just
    a pre-check, not a proof the alternative will actually work out -
    build_targeted_alternative() still runs the real team and checks.py on
    it."""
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
