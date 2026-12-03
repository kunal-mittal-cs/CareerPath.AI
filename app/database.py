"""MongoDB connection setup with bounded timeouts and a clear health probe."""
import logging
from pymongo import MongoClient
from pymongo.server_api import ServerApi

from app.config import MONGODB_URI, MONGODB_DATABASE

log = logging.getLogger(__name__)

client = MongoClient(
    MONGODB_URI,
    server_api=ServerApi("1"),
    serverSelectionTimeoutMS=5000,
    connectTimeoutMS=5000,
    socketTimeoutMS=10000,
    retryWrites=True,
)
db = client[MONGODB_DATABASE]


def test_database_connection():
    """Raise the driver's connection error when MongoDB is unavailable."""
    client.admin.command("ping")
    return True
