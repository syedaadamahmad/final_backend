# get_flights.py

import os
import re
import json
from dotenv import load_dotenv
from serpapi import GoogleSearch
from langchain_core.tools import tool
from typing import Optional

# --- New Imports for Caching ---
# Assuming utils.mongoDB is the correct path
# NOTE: The implementation of connect_db, generate_cache_key, get_cached_api_result,
# set_cached_api_result, and setup_cache_collection is assumed to be correct
# and accessible via this import path.
from utils.mongoDB import connect_db, generate_cache_key, get_cached_api_result, set_cached_api_result, setup_cache_collection
# --- End New Imports ---

load_dotenv()

# --- Caching Time-to-Live Constants ---
FLIGHT_LIST_TTL = 300 # 5 minutes for the general flight list
BOOKING_OPTIONS_TTL = 300 # 5 minutes for specific booking details
# --- End TTL Constants ---


AIRLINE_MAP = {
    "air india": "AI",
    "indigo": "6E",
    "spicejet": "SG",
    "goair": "G8",
    "vistara": "UK",
    "air asia": "I5",
    "akasa": "QP",
    "air india express": "IX",
    "alliance air": "9I",
    "star air": "S5",
    "flybig": "S9",
    "indiaone air": "I7",
    "fly91": "IC",
}

ANY_TOKENS = {"no preference"}

# --- Global MongoDB Client Connection ---
# Attempt to connect to MongoDB and set up the cache index immediately
mongo_client = connect_db()
if mongo_client:
    setup_cache_collection(mongo_client)
# --- End Global MongoDB Client Connection ---


def normalize_price(value):
    if not value:
        return None
    cleaned = re.sub(r"[^\d]", "", str(value))
    return cleaned if cleaned.isdigit() else None


def map_airlines(user_input):
    if not user_input:
        return None
    raw = str(user_input).lower().strip()
    if any(tok in raw for tok in ANY_TOKENS):
        return None
    airlines = [a.strip().lower() for a in raw.split(",") if a.strip()]
    codes = []
    for a in airlines:
        # Check if it's already a code (e.g., '6E', 'AI')
        if len(a) <= 3 and a.isalpha():
            codes.append(a.upper())
        # Check map for exact match
        elif a in AIRLINE_MAP:
            codes.append(AIRLINE_MAP[a])
        # Check map for partial/misspelled match
        else:
            for k, v in AIRLINE_MAP.items():
                if k.replace(" ", "") in a.replace(" ", ""):
                    codes.append(v)
                    break
    return ",".join(set(codes)) if codes else None


def is_flight_under_budget(flight, max_price):
    if not max_price:
        return True
    cleaned_max_price = normalize_price(max_price)
    if not cleaned_max_price:
        return True

    price_amount = None
    price_obj = flight.get("price", {})
    if isinstance(price_obj, dict):
        price_amount = price_obj.get("amount")
    if price_amount is None:
        price_amount = flight.get("price_amount")

    if price_amount:
        try:
            price_int = int(str(price_amount).replace(",", ""))
            return price_int <= int(cleaned_max_price)
        except Exception:
            return True
    return True


def get_flights(departure_id, arrival_id, departure_date, max_price=None, include_airlines=None):
    # 1. Build parameters and Cache Key
    params = {
        # Note: We keep "no_cache": True in params to prevent SerpAPI's internal caching,
        # relying instead on our MongoDB cache.
        "api_key": os.getenv("SERPAPI_API_KEY"),
        "engine": os.getenv("SEARCH_ENGINE"),
        "hl": os.getenv("LANGUAGE"),
        "gl": os.getenv("COUNTRY"),
        "currency": os.getenv("CURRENCY"),
        "no_cache": True,
        "type": os.getenv("FLIGHT_TYPE"),
        "departure_id": departure_id,
        "arrival_id": arrival_id,
        "outbound_date": departure_date,
    }

    if max_price:
        cleaned = normalize_price(max_price)
        if cleaned:
            params["max_price"] = cleaned
            print(f"🔎 [DEBUG] Using SerpAPI max_price filter: {cleaned}")

# Map airlines early to get the codes needed for both API and client-side filtering
    mapped_airlines_codes = map_airlines(include_airlines)
    if mapped_airlines_codes:
        # Send Filter to SerpAPI (Crucial for efficient search)
        params["include_airlines"] = mapped_airlines_codes
        print(f"✈️ [DEBUG] Sending API filter for airlines: {mapped_airlines_codes}")
    
    # Generate a cache key from core search parameters
    # The cache key MUST include the airline filter if one was used!
    cache_key_params = {k: params[k] for k in params if k not in ["api_key", "no_cache"]}
    cache_key = generate_cache_key(cache_key_params) # New caching logic

    # 2. Check Cache
    if mongo_client:
        cached_result = get_cached_api_result(mongo_client, cache_key) # New caching logic
        if cached_result:
            print(f"🔴 CACHE HIT: Data found in cache for key: {cache_key[:8]}...")
            return cached_result

    print("🔴 CACHE MISS: Data not found in cache or expired.")
    # 3. Cache Miss: Call API
    print("🔎 [DEBUG] Params sent to SerpAPI:", params)
    search = GoogleSearch(params)
    results = search.get_dict()

    all_flights = []
    best_flights = results.get("best_flights")
    other_flights = results.get("other_flights")

    if isinstance(best_flights, list):
        all_flights += best_flights
    if isinstance(other_flights, list):
        all_flights += other_flights

    print(f"🔎 [DEBUG] SerpAPI returned {len(all_flights)} valid flight entries")
    # Drop any non-dict or malformed entries
    all_flights = [f for f in all_flights if isinstance(f, dict)]

# 4. Client-Side Filter and Store Result in Cache

    final_flights = all_flights

    # --- FIX: Apply Client-Side Filter for Strict Enforcement ---
    if mapped_airlines_codes:
        # Create a set of the requested airline codes for fast lookup (e.g., {"6E"})
        requested_codes = set(mapped_airlines_codes.split(','))

        def flight_matches_airlines(flight):
            # Check the code of the first flight leg (most reliable primary identifier)
            first_leg = flight.get("flights", [{}])
            if first_leg and first_leg[0]:
                # Check two common places for the code: 'airline_code' or 'airline.code'
                first_leg_code = first_leg[0].get("airline_code") or first_leg[0].get("airline", {}).get("code")
                # Check if the primary code is in the requested set
                if first_leg_code and first_leg_code in requested_codes:
                    return True
            
            return False # Does not match a requested code

        initial_count = len(all_flights)
        # Apply the filter
        final_flights = [f for f in all_flights if flight_matches_airlines(f)]

        if initial_count != len(final_flights):
            print(f"🧹 [DEBUG] Client-side filter reduced flights from {initial_count} to {len(final_flights)} to enforce strict airline matching.")
    
    # 5. Caching the Final, Filtered Result
    if mongo_client and final_flights:
        print(f"📦 Data Stored in cache with key: {cache_key[:8]}... TTL: {FLIGHT_LIST_TTL}s.")
        set_cached_api_result(mongo_client, cache_key, final_flights, ttl_seconds=FLIGHT_LIST_TTL)

    # Note: The is_flight_under_budget filter is handled in the aggregator tool for now,
    # but the API filter usually does a good job. We return the result of the
    # API call + the strict airline filter (final_flights).
    return final_flights

def fetch_booking_options(booking_token, departure_date, departure_id, arrival_id):
    # 1. Build parameters and Cache Key
    base_params = {
        "departure_id": departure_id,
        "arrival_id": arrival_id,
        "outbound_date": departure_date,
        "booking_token": booking_token,
    }

    # Generate cache key from core search parameters
    cache_key = generate_cache_key(base_params) # New caching logic

    # 2. Check Cache
    if mongo_client:
        cached_booking_data = get_cached_api_result(mongo_client, cache_key) # New caching logic
        if cached_booking_data:
            print(f"🔴 CACHE HIT: Data found in cache for key: {cache_key[:8]}...")
            return cached_booking_data

    print("🔴 CACHE MISS: Data not found in cache or expired.")
    # 3. Cache Miss: Call API
    try:
        params = {
            "api_key": os.getenv("SERPAPI_API_KEY"),
            "engine": os.getenv("SEARCH_ENGINE"),
            "hl": os.getenv("LANGUAGE"),
            "gl": os.getenv("COUNTRY"),
            "currency": os.getenv("CURRENCY"),
            "type": os.getenv("FLIGHT_TYPE"),
            "no_cache": True,
            "show_hidden": "true",
            "deep_search": "true",
            # Add parameters for the API call
            **base_params
        }
        print("🔎 [DEBUG] Fetching booking options with:", base_params)
        search = GoogleSearch(params)
        booking_data = search.get_dict()

        # 4. Store Result in Cache
        if mongo_client and booking_data:
            print(f"📦 Data Stored in cache with key: {cache_key[:8]}... TTL: {BOOKING_OPTIONS_TTL}s.")
            # Set explicit TTL for booking options.
            set_cached_api_result(mongo_client, cache_key, booking_data, ttl_seconds=BOOKING_OPTIONS_TTL)

        return booking_data
    except Exception as e:
        print(f"❌ Error fetching booking options for token {booking_token}: {e}")
        return None


@tool("get_flight_with_aggregator", description="Fetch and enrich one-way or round-trip flight data with booking options.")
def get_flight_with_aggregator(
    departure_id: str,
    arrival_id: str,
    departure_date: str,
    include_airlines: Optional[str] = None,
    max_price: Optional[str] = None,
):
    print("🚀 [INFO] Running get_flight_with_aggregator")
    print("  Departure:", departure_id)
    print("  Arrival:", arrival_id)
    print("  Date:", departure_date)
    print("  Max Price:", max_price)
    print("  Airlines:", include_airlines)

    processed_max_price = None
    if max_price:
        lower = str(max_price).lower().strip()
        if any(p in lower for p in ["no budget", "any price", "unlimited", "no limit"]):
            processed_max_price = 50000
            print("🔓 [INFO] No price limit")
        else:
            processed_max_price = max_price

    # 1. Fetch Flights (Caching is handled inside get_flights, along with strict airline filtering)
    all_flights = get_flights(
        departure_id,
        arrival_id,
        departure_date,
        max_price=processed_max_price,
        include_airlines=include_airlines
    )

    # The is_flight_under_budget filter is kept here as a final safety check
    filtered = [
    f for f in all_flights
    if isinstance(f, dict) and is_flight_under_budget(f, processed_max_price)
    ]
    print(f"🔎 [DEBUG] Filtered {len(all_flights)} → {len(filtered)} under budget")

    enhanced = []
    api_calls = 0

    # 2. Iterate and Fetch Booking Options (Caching is handled inside fetch_booking_options)
    for flight in filtered:
        token = flight.get("booking_token")
        if not token:
            continue

        print(f"📞 [DEBUG] Looking up booking for token: {token[:10]}...")

        booking_data = fetch_booking_options(token, departure_date, departure_id, arrival_id)

        if not booking_data:
            continue

        # Logic to structure the final result
        selected = booking_data.get("selected_flights", [])
        booking_opts = booking_data.get("booking_options", [])

        flight_obj = []
        if selected and isinstance(selected, list):
            first = selected[0]
            if isinstance(first, dict) and first.get("flights"):
                flight_obj = first["flights"]

        enhanced.append({
            "flight_data": flight_obj,
            "booking_options": booking_opts,
        })
        api_calls += 1 # Only count successful enhancements

    print(f"✅ [INFO] Completed processing for {api_calls} flight/booking combinations.")
    return enhanced