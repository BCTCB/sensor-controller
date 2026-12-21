import os
from pathlib import Path

from dotenv import load_dotenv
from sqlalchemy import URL

ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / '.env')


def postgres_url() -> URL:
    return URL.create('postgresql+psycopg', username=os.getenv('POSTGRES_USER', 'sensor'),
                      password=os.environ['POSTGRES_PASSWORD'], host=os.getenv('POSTGRES_HOST', '127.0.0.1'),
                      port=int(os.getenv('POSTGRES_PORT', '15432')), database=os.getenv('POSTGRES_DB', 'sensor'))
