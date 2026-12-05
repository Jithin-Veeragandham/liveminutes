# Attendee settings for the cloud deployment (copied by deploy/vm/up.sh into the Attendee clone as
# attendee/settings/liveminutes_cloud.py, so it is also in the image the bot servers run).
# Attendee's development settings, with the database from the environment: Cloud SQL, its own user and password
# (the development settings hardcode a local Postgres user).
import os

from .development import *  # noqa: F401,F403
from .development import DATABASES

DATABASES["default"].update({
    "NAME": os.environ["POSTGRES_DB"],
    "USER": os.environ["POSTGRES_USER"],
    "PASSWORD": os.environ["POSTGRES_PASSWORD"],
    "HOST": os.environ["POSTGRES_HOST"],
    "PORT": os.environ.get("POSTGRES_PORT", "5432"),
    "CONN_MAX_AGE": 60,
})
