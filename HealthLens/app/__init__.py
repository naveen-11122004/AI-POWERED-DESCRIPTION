from flask import Flask
from flask_mail import Mail
from flask_socketio import SocketIO
import os
import certifi
from pymongo import MongoClient
from pymongo.server_api import ServerApi

app = Flask(__name__)
app.config["SECRET_KEY"] = os.getenv("SECRET_KEY", "your_secret_key")

# Prefer environment variable; fallback to the existing URI for local dev
app.config["MONGO_URI"] = os.getenv(
    "MONGO_URI",
    "mongodb+srv://naveenkrishnamoorthi2004:naveen2004@cluster0.p0knusk.mongodb.net/HealthLens?retryWrites=true&w=majority"
)

# Mail configuration
app.config['MAIL_SERVER'] = os.getenv('MAIL_SERVER', 'smtp.gmail.com')
app.config['MAIL_PORT'] = int(os.getenv('MAIL_PORT', '587'))
app.config['MAIL_USE_TLS'] = os.getenv('MAIL_USE_TLS', 'true').lower() == 'true'
app.config['MAIL_USERNAME'] = os.getenv('MAIL_USERNAME', 'navaneethakrishnanmk.22msc@kongu.edu')
app.config['MAIL_PASSWORD'] = os.getenv('MAIL_PASSWORD', 'ugdjbyqgkovgwqgv')
app.config['MAIL_DEFAULT_SENDER'] = os.getenv('MAIL_DEFAULT_SENDER', 'navaneethakrishnanmk.22msc@kongu.edu')

"""
Create a MongoDB client with fallback to local MongoDB if Atlas fails.
"""

def create_mongo_client():
    try:
        # Try connecting to local MongoDB first as it's more reliable
        try:
            # Try local MongoDB
            local_client = MongoClient("mongodb://127.0.0.1:27017/", serverSelectionTimeoutMS=5000)
            local_client.admin.command('ping')
            print("Connected to local MongoDB")
            return local_client
        except Exception as local_e:
            print(f"Local MongoDB failed: {local_e}")
            
            # Fallback to Atlas with longer timeout
            _tls_ca_file = os.getenv("MONGO_TLS_CA_FILE") or certifi.where()
            _tls_insecure = os.getenv("MONGO_TLS_INSECURE", "false").lower() == "true"
            _mongo_client = MongoClient(
                app.config["MONGO_URI"],
                tls=True,
                tlsAllowInvalidCertificates=_tls_insecure,
                tlsCAFile=_tls_ca_file,
                serverSelectionTimeoutMS=30000,  # Longer timeout for Atlas
                server_api=ServerApi("1")
            )
            # Test connection
            _mongo_client.admin.command('ping')
            print("Connected to MongoDB Atlas")
            return _mongo_client
    except Exception as e:
        print(f"Both MongoDB connections failed: {e}")
        # Create in-memory mock for development
        print("Using in-memory mock database")
        return None

_mongo_client = create_mongo_client()

if _mongo_client:
    # Infer DB name from URI if present; default to 'HealthLens'
    _default_db_name = "HealthLens"
    try:
        _db_in_uri = app.config["MONGO_URI"].split("/")[-1].split("?")[0]
        _db_name = _db_in_uri or _default_db_name
    except Exception:
        _db_name = _default_db_name

    class _SimpleMongo:
        def __init__(self, client, db_name):
            self.client = client
            self.db_name = db_name
            self.db = client[db_name]

        def __getattr__(self, name):
            return getattr(self.db, name)

    mongo = _SimpleMongo(_mongo_client, _db_name)
else:
    # Mock database for development
    class MockMongo:
        def __init__(self):
            self.collections = {}

        def __getattr__(self, name):
            if name not in self.collections:
                self.collections[name] = MockCollection()
            return self.collections[name]

    class MockCollection:
        def __init__(self):
            self.data = []
            self._id_counter = 1

        def find(self, query=None):
            return MockCursor(self.data)

        def find_one(self, query=None):
            if not self.data:
                return None
            return self.data[0]

        def insert_one(self, doc):
            doc['_id'] = self._id_counter
            self._id_counter += 1
            self.data.append(doc)
            return MockResult(doc['_id'])

        def insert_many(self, docs):
            for doc in docs:
                self.insert_one(doc)
            return MockResult(len(docs))

        def delete_many(self, query=None):
            old_count = len(self.data)
            self.data.clear()
            return MockResult(old_count)

        def count_documents(self, query=None):
            return len(self.data)

    class MockCursor:
        def __init__(self, data):
            self.data = data
            self.index = 0

        def __iter__(self):
            return self

        def __next__(self):
            if self.index >= len(self.data):
                raise StopIteration
            item = self.data[self.index]
            self.index += 1
            return item

        def limit(self, n):
            return self

    class MockResult:
        def __init__(self, value):
            self.inserted_id = value
            self.inserted_ids = [value] if isinstance(value, int) else []

    mongo = MockMongo()
    print("Using mock database - data will not persist")

mail = Mail(app)

socketio = SocketIO(app, async_mode="threading")

from app import routes
