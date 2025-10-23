# utils/mongoDB.py
import os
from dotenv import load_dotenv
from pymongo import MongoClient, errors
from datetime import datetime, timedelta
import hashlib
import json

load_dotenv()

# --- Configuration Constants ---
# Use 5000ms (5 seconds) for connection timeout
MONGO_TIMEOUT_MS = 5000
# 5 minutes in seconds for TTL (Time-To-Live) for cache entries
CACHE_TTL_SECONDS = 5 * 60
CACHE_COLLECTION = "api_cache"
# -------------------------------

def connect_db():
    """
    Connects to MongoDB Atlas and returns a client.
    Handles errors and prints connection status.
    """
    uri = os.getenv("MONGO_DB_URI")
    if not uri:
        print("❌ MONGO_DB_URI not set in env")
        return None
    try:
        client = MongoClient(uri, serverSelectionTimeoutMS=MONGO_TIMEOUT_MS)
        client.admin.command("ping")
        print("✅ Successfully connected to MongoDB Atlas")
        return client
    except errors.ServerSelectionTimeoutError as e:
        print("❌ Connection timed out. Check your URI and internet connection.")
        print("Error:", e)
        return None
    except Exception as e:
        print("❌ Failed to connect to MongoDB Atlas.")
        print("Error:", e)
        return None

def get_collection(client, collection: str):
    if client is None:
        print("⚠️ No MongoDB client available. Returning None.")
        return None
    db_name = os.getenv("DB_NAME")
    if not db_name:
        print("❌ DB_NAME not set in env")
        return None
    db = client[db_name]
    collection_obj = db[collection]
    return collection_obj

# --- Caching Functions ---

def setup_cache_collection(client):
    """
    Ensures the 'api_cache' collection has a TTL index on the 'expireAt' field.
    This should be called once on application startup.
    """
    coll = get_collection(client, CACHE_COLLECTION)
    if coll is None:
        return
    try:
        coll.create_index("_id", unique=True)
        coll.create_index("expireAt", expireAfterSeconds=0, name="ttl_index_api_cache")
        print(f"✅ TTL index and unique index ensured on '{CACHE_COLLECTION}' collection.")
    except Exception as e:
        print(f"⚠️ Could not create TTL index on {CACHE_COLLECTION}. It might already exist.")

def generate_cache_key(query_params: dict) -> str:
    """
    Generates a unique and deterministic cache key from the API request parameters.
    :param query_params: A dictionary of parameters used in the API call.
    :return: A SHA256 hash string.
    """
    key_string = json.dumps(query_params, sort_keys=True)
    return hashlib.sha256(key_string.encode('utf-8')).hexdigest()

def get_cached_api_result(client, cache_key: str):
    """
    Retrieves cached data using a key.
    :param client: MongoDB client object.
    :param cache_key: Unique key for the API request.
    :return: The cached JSON data (dict) or None.
    """
    coll = get_collection(client, CACHE_COLLECTION)
    if coll is None:
        return None
    cached_doc = coll.find_one({"_id": cache_key}, {"_id": 0, "data": 1})
    if cached_doc:
        print("🟢 CACHE HIT: Data retrieved from MongoDB cache.")
        return cached_doc.get("data")
    else:
        print("🔴 CACHE MISS: Data not found in cache or expired.")
        return None

def set_cached_api_result(client, cache_key: str, data: dict, ttl_seconds: int = None):
    """
    Stores API result data into the cache with a TTL. Uses replace_one.
    :param client: MongoDB client object.
    :param cache_key: Unique key for the API request.
    :param data: The JSON result from the API call.
    :param ttl_seconds: OPTIONAL. The TTL in seconds. If None, uses CACHE_TTL_SECONDS.
    """
    coll = get_collection(client, CACHE_COLLECTION)
    if coll is None:
        return
    ttl = ttl_seconds if ttl_seconds is not None else CACHE_TTL_SECONDS
    expire_at = datetime.utcnow() + timedelta(seconds=ttl)
    cache_document = {
        "_id": cache_key,
        "data": data,
        "createdAt": datetime.utcnow(),
        "expireAt": expire_at
    }
    try:
        result = coll.replace_one({"_id": cache_key}, cache_document, upsert=True)
        if result.upserted_id:
            action = "Stored"
        elif result.matched_count > 0:
            action = "Replaced"
        else:
            action = "Processed"
        print(f"📦 Data {action} in cache with key: {cache_key[:8]}... TTL: {ttl}s.")
    except Exception as e:
        print(f"❌ Error storing data in cache: {e}")

# --- Existing Utility Functions (for context) ---

def insert_vector_data(collection:str, csv_file:str):
    """
    Helper wrapper to call create_vector_store.insert_csv_with_embeddings
    """
    try:
        from utils import create_vector_store
    except ImportError:
        print("⚠️ Cannot import create_vector_store. Skipping insert_vector_data.")
        return
    mongo_client = connect_db()
    coll = get_collection(mongo_client, collection)
    if coll:
        create_vector_store.insert_csv_with_embeddings(csv_file, coll)

def get_all_deals(collection_name: str = "flight_coupons"):
    """
    Return list of deals from MongoDB (no _id, no embedding).
    """
    client = connect_db()
    coll = get_collection(client, collection_name)
    if coll is None:
        return []
    try:
        docs = list(coll.find({}, {"_id": 0, "embedding": 0}))
        return docs
    except Exception as e:
        print(f"[get_all_deals] error: {e}")
        return []

# # utils/mongoDB.py
# import os
# from dotenv import load_dotenv
# from pymongo import MongoClient, errors

# load_dotenv()

# def connect_db():
#     """
#     Connects to MongoDB Atlas and returns a client.
#     Handles errors and prints connection status.
#     """
#     uri = os.getenv("MONGO_DB_URI")
#     if not uri:
#         print("❌ MONGO_DB_URI not set in env")
#         return None

#     try:
#         client = MongoClient(uri, serverSelectionTimeoutMS=5000)
#         client.admin.command("ping")  # test connection
#         print("✅ Successfully connected to MongoDB Atlas")
#         return client
#     except errors.ServerSelectionTimeoutError as e:
#         print("❌ Connection timed out. Check your URI and internet connection.")
#         print("Error:", e)
#         return None
#     except Exception as e:
#         print("❌ Failed to connect to MongoDB Atlas.")
#         print("Error:", e)
#         return None

# def get_collection(client, collection: str):
#     if client is None:
#         print("⚠️ No MongoDB client available. Returning None.")
#         return None

#     db_name = os.getenv("DB_NAME")
#     if not db_name:
#         print("❌ DB_NAME not set in env")
#         return None

#     db = client[db_name]
#     collection = db[collection]
#     return collection

# def insert_vector_data(collection:str, csv_file:str):
#     """
#     Helper wrapper to call create_vector_store.insert_csv_with_embeddings
#     """
#     from utils import create_vector_store
#     mongo_client = connect_db()
#     coll = get_collection(mongo_client, collection)
#     create_vector_store.insert_csv_with_embeddings(csv_file, coll)

# def get_all_deals(collection_name: str = "flight_coupons"):
#     """
#     Return list of deals from MongoDB (no _id, no embedding).
#     """
#     client = connect_db()
#     coll = get_collection(client, collection_name)
#     if coll is None:
#         return []
#     try:
#         docs = list(coll.find({}, {"_id": 0, "embedding": 0}))
#         return docs
#     except Exception as e:
#         print(f"[get_all_deals] error: {e}")
#         return []