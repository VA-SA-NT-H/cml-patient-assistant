import os
import psycopg2
import psycopg2.extras
from datetime import datetime, timezone
from dotenv import load_dotenv

# Load .env before capturing DATABASE_URL at import time
load_dotenv()

from encryption import encrypt_value, decrypt_value, encrypt_optional, decrypt_maybe, is_encrypted_value
from lab_values import canonicalize_lab_value

DATABASE_URL = os.environ.get("DATABASE_URL")


def get_db_connection():
    """Get a PostgreSQL connection with RealDictCursor."""
    conn = psycopg2.connect(DATABASE_URL)
    conn.autocommit = False
    return conn


def create_user(user_id: str, email: str, name: str = None, picture_url: str = None,
                login_intent: str = None) -> dict:
    """Create or update a user from Google OAuth.

    login_intent ('patient' | 'support') is the role chosen at login; it is
    only overwritten when provided, so plain profile refreshes keep it.
    """
    if login_intent not in (None, "patient", "support"):
        raise ValueError(f"Invalid login intent: {login_intent}")
    conn = get_db_connection()
    cursor = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
    cursor.execute("""
        INSERT INTO users (user_id, email, name, picture_url, created_at, last_login, login_intent)
        VALUES (%s, %s, %s, %s, NOW(), NOW(), COALESCE(%s, 'patient'))
        ON CONFLICT(user_id) DO UPDATE SET
            last_login = NOW(),
            name = COALESCE(EXCLUDED.name, users.name),
            picture_url = COALESCE(EXCLUDED.picture_url, users.picture_url),
            login_intent = COALESCE(%s, users.login_intent)
    """, (user_id, email, name, picture_url, login_intent, login_intent))
    conn.commit()
    user = get_user_by_id(user_id)
    conn.close()
    return user


def get_user_by_id(user_id: str) -> dict:
    """Get user by Google OAuth subject ID."""
    conn = get_db_connection()
    cursor = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
    cursor.execute("SELECT * FROM users WHERE user_id = %s", (user_id,))
    row = cursor.fetchone()
    conn.close()
    return dict(row) if row else None


def get_user_by_email(email: str) -> dict:
    """Get user by email address."""
    conn = get_db_connection()
    cursor = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
    cursor.execute("SELECT * FROM users WHERE email = %s", (email,))
    row = cursor.fetchone()
    conn.close()
    return dict(row) if row else None


# ---------------------------------------------------------------------------
# Caregiver access grants (invite -> pending -> accepted / declined / revoked)
# ---------------------------------------------------------------------------

def _get_grant_row(patient_id: str, email: str) -> dict:
    """Get a grant row by patient + caregiver email regardless of status."""
    conn = get_db_connection()
    cursor = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
    cursor.execute(
        "SELECT * FROM access_grants WHERE patient_id = %s AND caregiver_email = %s",
        (patient_id, email),
    )
    row = cursor.fetchone()
    conn.close()
    return dict(row) if row else None


def get_grant(invite_id: int) -> dict:
    """Get a single grant by id."""
    conn = get_db_connection()
    cursor = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
    cursor.execute("SELECT * FROM access_grants WHERE id = %s", (invite_id,))
    row = cursor.fetchone()
    conn.close()
    return dict(row) if row else None


def create_invite(patient_id: str, email: str, role: str = "viewer") -> dict:
    """Create (or reactivate) a pending invite for a caregiver email.

    role: 'viewer' (read-only) or 'editor' (may edit the patient's records).
    Raises ValueError for self-invites, an invalid role, or when an invite
    is already pending/accepted.
    """
    email = email.strip().lower()
    if role not in ("viewer", "editor"):
        raise ValueError("Invalid role")
    patient = get_user_by_id(patient_id) or {}
    if email == (patient.get("email") or "").strip().lower():
        raise ValueError("Cannot invite yourself")
    existing = _get_grant_row(patient_id, email)
    if existing and existing["status"] in ("pending", "accepted"):
        raise ValueError("Invite already exists")
    # No row, or previous row was revoked -> upsert to pending
    conn = get_db_connection()
    cursor = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
    cursor.execute(
        """
        INSERT INTO access_grants (patient_id, caregiver_email, status, role)
        VALUES (%s, %s, 'pending', %s)
        ON CONFLICT (patient_id, caregiver_email)
        DO UPDATE SET status = 'pending', role = EXCLUDED.role, updated_at = NOW()
        RETURNING *
        """,
        (patient_id, email, role),
    )
    row = cursor.fetchone()
    conn.commit()
    conn.close()
    return dict(row)


def update_invite_role(invite_id: int, patient_id: str, role: str) -> dict:
    """Change the access role (viewer/editor) of a pending or accepted grant.

    Scoped to the owning patient. Raises ValueError for an invalid role;
    returns None when the grant does not exist, belongs to another patient,
    or is already revoked.
    """
    if role not in ("viewer", "editor"):
        raise ValueError("Invalid role")
    conn = get_db_connection()
    cursor = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
    cursor.execute(
        """
        UPDATE access_grants
        SET role = %s, updated_at = NOW()
        WHERE id = %s AND patient_id = %s AND status IN ('pending', 'accepted')
        RETURNING *
        """,
        (role, invite_id, patient_id),
    )
    row = cursor.fetchone()
    conn.commit()
    conn.close()
    return dict(row) if row else None


def get_invites(patient_id: str) -> list:
    """Outgoing invites for a patient (pending + accepted) with caregiver info."""
    conn = get_db_connection()
    cursor = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
    cursor.execute(
        """
        SELECT g.*, u.name AS caregiver_name, u.picture_url AS caregiver_picture_url
        FROM access_grants g
        LEFT JOIN users u ON LOWER(u.email) = g.caregiver_email
        WHERE g.patient_id = %s AND g.status IN ('pending', 'accepted')
        ORDER BY g.created_at DESC
        """,
        (patient_id,),
    )
    rows = [dict(r) for r in cursor.fetchall()]
    conn.close()
    return rows


def delete_invite(invite_id: int, patient_id: str) -> bool:
    """Revoke/withdraw an invite. Scoped to the owning patient.

    Sets status='revoked' (so a later re-invite can reactivate it) and
    recomputes the caregiver's role. Returns False when not found.
    """
    conn = get_db_connection()
    cursor = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
    cursor.execute(
        """
        UPDATE access_grants
        SET status = 'revoked', updated_at = NOW()
        WHERE id = %s AND patient_id = %s AND status != 'revoked'
        RETURNING caregiver_email
        """,
        (invite_id, patient_id),
    )
    row = cursor.fetchone()
    conn.commit()
    conn.close()
    if not row:
        return False
    caregiver = get_user_by_email(dict(row)["caregiver_email"])
    if caregiver:
        recompute_user_role(caregiver["user_id"])
    return True


def get_incoming_invites(email: str) -> list:
    """Pending invites addressed to a caregiver email, with patient info."""
    email = email.strip().lower()
    conn = get_db_connection()
    cursor = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
    cursor.execute(
        """
        SELECT g.id, g.patient_id, g.role, g.created_at,
               u.name AS patient_name, u.picture_url AS patient_picture_url
        FROM access_grants g
        JOIN users u ON u.user_id = g.patient_id
        WHERE g.caregiver_email = %s AND g.status = 'pending'
        ORDER BY g.created_at DESC
        """,
        (email,),
    )
    rows = [dict(r) for r in cursor.fetchall()]
    conn.close()
    return rows


def accept_invite(invite_id: int, email: str, caregiver_user_id: str = None) -> dict:
    """Accept a pending invite. Email must match the invitee.

    Binds caregiver_user_id (explicit arg, else resolved from the email's
    user row) so recycled email addresses cannot inherit accepted grants.

    Raises ValueError when the invite is missing, not pending, or belongs
    to a different email.
    """
    email = email.strip().lower()
    row = get_grant(invite_id)
    if not row or row["status"] != "pending" or row["caregiver_email"] != email:
        raise ValueError("Invite not found")
    caregiver = get_user_by_email(email)
    bound_user_id = caregiver_user_id or (caregiver["user_id"] if caregiver else None)
    conn = get_db_connection()
    cursor = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
    cursor.execute(
        "UPDATE access_grants SET status = 'accepted', caregiver_user_id = %s, updated_at = NOW() WHERE id = %s RETURNING *",
        (bound_user_id, invite_id),
    )
    updated = dict(cursor.fetchone())
    conn.commit()
    conn.close()
    if caregiver:
        recompute_user_role(caregiver["user_id"])
    return updated


def decline_invite(invite_id: int, email: str) -> bool:
    """Decline a pending invite by deleting the row. Returns False when not found."""
    email = email.strip().lower()
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute(
        "DELETE FROM access_grants WHERE id = %s AND caregiver_email = %s AND status = 'pending'",
        (invite_id, email),
    )
    deleted = cursor.rowcount
    conn.commit()
    conn.close()
    return deleted > 0


def get_active_grants_for_caregiver(email: str, user_id: str = None) -> list:
    """All accepted grants for this caregiver.

    With user_id: grants bound to that user, plus legacy unbound grants
    (caregiver_user_id IS NULL) matching the email — recycled-email accounts
    cannot claim grants bound to someone else.
    """
    email = email.strip().lower()
    conn = get_db_connection()
    cursor = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
    if user_id:
        cursor.execute(
            """SELECT * FROM access_grants
               WHERE status = 'accepted'
                 AND (caregiver_user_id = %s OR (caregiver_user_id IS NULL AND caregiver_email = %s))
               ORDER BY created_at""",
            (user_id, email),
        )
    else:
        cursor.execute(
            "SELECT * FROM access_grants WHERE caregiver_email = %s AND status = 'accepted' ORDER BY created_at",
            (email,),
        )
    rows = [dict(r) for r in cursor.fetchall()]
    conn.close()
    return rows


def get_active_grants_for_patient(patient_id: str) -> list:
    """All accepted grants where this patient is the data owner."""
    conn = get_db_connection()
    cursor = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
    cursor.execute(
        "SELECT * FROM access_grants WHERE patient_id = %s AND status = 'accepted' ORDER BY created_at",
        (patient_id,),
    )
    rows = [dict(r) for r in cursor.fetchall()]
    conn.close()
    return rows


def get_active_grant(patient_id: str, email: str, user_id: str = None) -> dict:
    """Accepted grant for a patient/caregiver pair, or None.

    With user_id: bound grants match on user_id; legacy unbound grants
    (caregiver_user_id IS NULL) still match on email during transition.
    """
    email = email.strip().lower()
    conn = get_db_connection()
    cursor = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
    if user_id:
        cursor.execute(
            """
            SELECT * FROM access_grants
            WHERE patient_id = %s AND status = 'accepted'
              AND (caregiver_user_id = %s OR (caregiver_user_id IS NULL AND caregiver_email = %s))
            """,
            (patient_id, user_id, email),
        )
    else:
        cursor.execute(
            """
            SELECT * FROM access_grants
            WHERE patient_id = %s AND caregiver_email = %s AND status = 'accepted'
            """,
            (patient_id, email),
        )
    row = cursor.fetchone()
    conn.close()
    return dict(row) if row else None


def touch_grant(grant_id: int, field: str) -> None:
    """Update last_viewed_at or last_chated_at on a grant."""
    if field not in ("last_viewed_at", "last_chated_at"):
        raise ValueError(f"Invalid activity field: {field}")
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute(
        f"UPDATE access_grants SET {field} = NOW() WHERE id = %s",
        (grant_id,),
    )
    conn.commit()
    conn.close()


# ---------------------------------------------------------------------------
# Patient <-> supporter direct messages (one thread per access grant)
# ---------------------------------------------------------------------------

def _supporter_message_dict(row) -> dict:
    """Serialize a supporter_messages row: decrypt content, ISO timestamps."""
    m = dict(row)
    m["content"] = decrypt_maybe(m.get("content"))
    for field in ("created_at", "read_at"):
        value = m.get(field)
        if hasattr(value, "isoformat"):
            m[field] = value.isoformat()
    return m


def create_supporter_message(grant_id: int, patient_id: str, caregiver_user_id: str,
                               sender_user_id: str, sender_role: str, content: str) -> dict:
    """Persist one direct message (encrypted at rest) and return it decrypted."""
    conn = get_db_connection()
    cursor = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
    cursor.execute(
        """
        INSERT INTO supporter_messages
            (grant_id, patient_id, caregiver_user_id, sender_user_id, sender_role, content)
        VALUES (%s, %s, %s, %s, %s, %s)
        RETURNING *
        """,
        (grant_id, patient_id, caregiver_user_id, sender_user_id, sender_role,
         encrypt_value(content)),
    )
    row = cursor.fetchone()
    conn.commit()
    conn.close()
    return _supporter_message_dict(row)


def list_supporter_messages(grant_id: int, after_id: int = None, limit: int = 100) -> list:
    """Messages for one grant thread, ascending by id (decrypted)."""
    limit = max(1, min(int(limit or 100), 500))
    conn = get_db_connection()
    cursor = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
    if after_id:
        cursor.execute(
            "SELECT * FROM supporter_messages WHERE grant_id = %s AND id > %s ORDER BY id ASC LIMIT %s",
            (grant_id, after_id, limit),
        )
    else:
        cursor.execute(
            "SELECT * FROM supporter_messages WHERE grant_id = %s ORDER BY id ASC LIMIT %s",
            (grant_id, limit),
        )
    rows = cursor.fetchall()
    conn.close()
    return [_supporter_message_dict(r) for r in rows]


def mark_supporter_messages_read(grant_id: int, reader_user_id: str) -> int:
    """Mark the counterpart's messages in this thread as read. Returns count."""
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute(
        """
        UPDATE supporter_messages SET read_at = NOW()
        WHERE grant_id = %s AND sender_user_id <> %s AND read_at IS NULL
        """,
        (grant_id, reader_user_id),
    )
    updated = cursor.rowcount
    conn.commit()
    conn.close()
    return updated


def delete_supporter_messages(grant_id: int, sender_user_id: str, message_ids: list) -> list:
    """Delete specified messages sent by sender_user_id within grant_id.

    Returns the list of deleted message IDs.
    """
    clean_ids = sorted({int(mid) for mid in (message_ids or [])})
    if not clean_ids:
        return []
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute(
        """
        DELETE FROM supporter_messages
        WHERE grant_id = %s AND sender_user_id = %s AND id = ANY(%s)
        RETURNING id
        """,
        (grant_id, sender_user_id, clean_ids),
    )
    deleted = [row[0] for row in cursor.fetchall()]
    conn.commit()
    conn.close()
    return deleted


def get_supporter_threads(user_id: str) -> list:
    """Accepted-grant threads for a user (patient or supporter side).

    Each row: grant/counterpart identity, decrypted last message + time,
    and unread count (counterpart messages with read_at IS NULL).
    """
    conn = get_db_connection()
    cursor = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
    cursor.execute(
        """
        SELECT g.id AS grant_id, g.patient_id, g.caregiver_user_id,
            CASE WHEN g.patient_id = %s THEN g.caregiver_user_id ELSE g.patient_id END AS counterpart_user_id,
            cu.name AS counterpart_name, cu.picture_url AS counterpart_picture_url,
            cu.email AS counterpart_email,
            lm.content AS last_message_encrypted, lm.created_at AS last_at, lm.id AS last_message_id,
            (SELECT COUNT(*) FROM supporter_messages um
             WHERE um.grant_id = g.id AND um.sender_user_id <> %s AND um.read_at IS NULL) AS unread_count
        FROM access_grants g
        JOIN users cu ON cu.user_id = CASE WHEN g.patient_id = %s THEN g.caregiver_user_id ELSE g.patient_id END
        LEFT JOIN LATERAL (
            SELECT * FROM supporter_messages m WHERE m.grant_id = g.id ORDER BY m.id DESC LIMIT 1
        ) lm ON TRUE
        WHERE g.status = 'accepted' AND (g.patient_id = %s OR g.caregiver_user_id = %s)
        ORDER BY COALESCE(lm.created_at, g.created_at) DESC
        """,
        (user_id, user_id, user_id, user_id, user_id),
    )
    rows = cursor.fetchall()
    conn.close()
    threads = []
    for r in rows:
        t = dict(r)
        t["last_message"] = decrypt_maybe(t.pop("last_message_encrypted", None))
        if hasattr(t.get("last_at"), "isoformat"):
            t["last_at"] = t["last_at"].isoformat()
        t["unread_count"] = int(t.get("unread_count") or 0)
        threads.append(t)
    return threads


def revoke_token(jti: str, expires_at) -> None:
    """Revoke a JWT by its jti until its natural expiry (idempotent)."""
    if not jti:
        return
    if expires_at is None:
        expires_at = datetime.now(timezone.utc)
    elif isinstance(expires_at, (int, float)):
        expires_at = datetime.fromtimestamp(expires_at, tz=timezone.utc)
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute(
        "INSERT INTO revoked_tokens (jti, expires_at) VALUES (%s, %s) ON CONFLICT (jti) DO NOTHING",
        (jti, expires_at),
    )
    conn.commit()
    conn.close()


def is_token_revoked(jti: str) -> bool:
    """True if this jti was revoked and has not yet reached natural expiry."""
    if not jti:
        return False
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT 1 FROM revoked_tokens WHERE jti = %s AND expires_at > NOW()", (jti,))
    revoked = cursor.fetchone() is not None
    conn.close()
    return revoked


def consume_one_time_jti(jti: str, expires_at) -> bool:
    """Atomically claim a one-time jti in revoked_tokens. True iff unused."""
    if not jti:
        return False
    if expires_at is None:
        expires_at = datetime.now(timezone.utc)
    elif isinstance(expires_at, (int, float)):
        expires_at = datetime.fromtimestamp(expires_at, tz=timezone.utc)
    conn = get_db_connection()
    try:
        cursor = conn.cursor()
        cursor.execute(
            "INSERT INTO revoked_tokens (jti, expires_at) VALUES (%s, %s) "
            "ON CONFLICT (jti) DO NOTHING RETURNING jti",
            (jti, expires_at),
        )
        claimed = cursor.fetchone() is not None
        conn.commit()
        return claimed
    finally:
        conn.close()


def recompute_user_role(user_id: str) -> str:
    """Recompute users.role from login intent, accepted grants and own lab data.

    intent 'support' -> always 'support' (read-only supporter account).
    otherwise (default 'patient'): 0 accepted grants -> 'patient';
    >0 with own lab_results -> 'both'; >0 without -> 'support'.
    """
    conn = get_db_connection()
    cursor = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
    cursor.execute("SELECT login_intent FROM users WHERE user_id = %s", (user_id,))
    row = cursor.fetchone()
    if not row:
        conn.close()
        return "patient"
    if (row["login_intent"] or "patient") == "support":
        cursor.execute("UPDATE users SET role = 'support' WHERE user_id = %s", (user_id,))
        conn.commit()
        conn.close()
        return "support"
    cursor.execute(
        """
        SELECT COUNT(*) AS n FROM access_grants
        WHERE status = 'accepted'
          AND (caregiver_user_id = %s
               OR (caregiver_user_id IS NULL
                   AND caregiver_email = (SELECT email FROM users WHERE user_id = %s)))
        """,
        (user_id, user_id),
    )
    accepted = cursor.fetchone()["n"]
    cursor.execute("SELECT COUNT(*) AS n FROM lab_results WHERE user_id = %s", (user_id,))
    own = cursor.fetchone()["n"]
    role = "patient" if accepted == 0 else ("both" if own > 0 else "support")
    cursor.execute("UPDATE users SET role = %s WHERE user_id = %s", (role, user_id))
    conn.commit()
    conn.close()
    return role


def get_session_owner(session_id: str) -> str:
    """Return the user_id that owns a session, or None."""
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT user_id FROM sessions WHERE session_id = %s", (session_id,))
    row = cursor.fetchone()
    conn.close()
    return row[0] if row else None


def init_db():
    """Initializes the PostgreSQL database schema."""
    try:
        conn = get_db_connection()
        cursor = conn.cursor()

        cursor.execute('''
            CREATE TABLE IF NOT EXISTS users (
                user_id TEXT PRIMARY KEY,
                email TEXT NOT NULL UNIQUE,
                name TEXT,
                picture_url TEXT,
                created_at TEXT NOT NULL,
                last_login TEXT
            )
        ''')

        cursor.execute('''
            CREATE TABLE IF NOT EXISTS sessions (
                session_id TEXT PRIMARY KEY,
                title TEXT,
                created_at TEXT,
                user_id TEXT REFERENCES users(user_id)
            )
        ''')

        cursor.execute('''
            CREATE TABLE IF NOT EXISTS messages (
                id SERIAL PRIMARY KEY,
                session_id TEXT,
                role TEXT,
                content TEXT,
                FOREIGN KEY (session_id) REFERENCES sessions (session_id)
            )
        ''')

        cursor.execute('''
            CREATE TABLE IF NOT EXISTS lab_results (
                id SERIAL PRIMARY KEY,
                test_type TEXT NOT NULL,
                value TEXT NOT NULL,
                unit TEXT NOT NULL,
                reference_range TEXT,
                test_date TEXT NOT NULL,
                notes TEXT,
                created_at TEXT NOT NULL,
                user_id TEXT REFERENCES users(user_id)
            )
        ''')

        cursor.execute('''
            CREATE TABLE IF NOT EXISTS treatments (
                id SERIAL PRIMARY KEY,
                drug_name TEXT NOT NULL,
                dosage_mg INTEGER NOT NULL,
                start_date TEXT NOT NULL,
                end_date TEXT,
                reason_for_change TEXT,
                created_at TEXT NOT NULL,
                user_id TEXT REFERENCES users(user_id)
            )
        ''')

        cursor.execute('''
            CREATE TABLE IF NOT EXISTS checkup_records (
                id SERIAL PRIMARY KEY,
                checkup_date TEXT NOT NULL,
                doctor_advice TEXT,
                medications_bought TEXT,
                medication_cost TEXT,
                created_at TEXT NOT NULL,
                user_id TEXT REFERENCES users(user_id)
            )
        ''')

        cursor.execute('''
            CREATE TABLE IF NOT EXISTS user_settings (
                key TEXT NOT NULL,
                value TEXT NOT NULL,
                user_id TEXT REFERENCES users(user_id),
                PRIMARY KEY (key, user_id)
            )
        ''')

        cursor.execute('''
            CREATE TABLE IF NOT EXISTS checkup_reminders (
                id SERIAL PRIMARY KEY,
                reminder_date TEXT NOT NULL,
                bring_items TEXT,
                created_at TEXT NOT NULL,
                user_id TEXT REFERENCES users(user_id)
            )
        ''')

        cursor.execute('''
            CREATE TABLE IF NOT EXISTS access_grants (
                id SERIAL PRIMARY KEY,
                patient_id TEXT NOT NULL REFERENCES users(user_id),
                caregiver_email TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status IN ('pending','accepted','revoked')),
                last_viewed_at TIMESTAMPTZ,
                last_chated_at TIMESTAMPTZ,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                UNIQUE(patient_id, caregiver_email)
            )
        ''')

        # Direct patient <-> supporter messages, one thread per access grant.
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS supporter_messages (
                id SERIAL PRIMARY KEY,
                grant_id INTEGER NOT NULL REFERENCES access_grants(id),
                patient_id TEXT NOT NULL,
                caregiver_user_id TEXT NOT NULL,
                sender_user_id TEXT NOT NULL,
                sender_role TEXT NOT NULL CHECK (sender_role IN ('patient','supporter')),
                content TEXT NOT NULL,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                read_at TIMESTAMPTZ
            )
        ''')

        cursor.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS role TEXT NOT NULL DEFAULT 'patient'")
        cursor.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS login_intent TEXT NOT NULL DEFAULT 'patient'")
        # Grant access level: 'viewer' (read-only) or 'editor' (may edit records)
        cursor.execute("ALTER TABLE access_grants ADD COLUMN IF NOT EXISTS role TEXT NOT NULL DEFAULT 'viewer'")
        cursor.execute("ALTER TABLE access_grants ADD COLUMN IF NOT EXISTS caregiver_user_id TEXT")
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS revoked_tokens (
                jti TEXT PRIMARY KEY,
                expires_at TIMESTAMPTZ NOT NULL
            )
        ''')

        # Indexes for performance on user_id lookups
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_sessions_user_id ON sessions(user_id)')
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_lab_results_user_id ON lab_results(user_id)')
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_treatments_user_id ON treatments(user_id)')
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_checkup_records_user_id ON checkup_records(user_id)')
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_user_settings_user_id ON user_settings(user_id)')
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_checkup_reminders_user_id ON checkup_reminders(user_id)')
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_access_grants_caregiver_email ON access_grants(caregiver_email)')
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_access_grants_patient_id ON access_grants(patient_id)')
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_supporter_messages_grant ON supporter_messages(grant_id, id)')
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_supporter_messages_sender ON supporter_messages(sender_user_id)')

        conn.commit()
        conn.close()
        print("[init_db] Database initialized successfully")

        # Run cleanup and migration
        try:
            cleanup_expired_reminders()
            migrate_checkup_settings()
        except Exception as e:
            print(f"[init_db] Cleanup/migration warning: {e}")
    except Exception as e:
        # Loud, but non-fatal: the app can still serve /health, while requests fail loudly.
        print(f"[init_db] WARNING: Database initialization failed: {e}")
        print("[init_db] The app will continue starting. Tables will be created on first successful connection.")


def create_new_session(session_id: str, title: str, user_id: str = None):
    """Creates a new chat session."""
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute(
        "INSERT INTO sessions (session_id, title, created_at, user_id) VALUES (%s, %s, %s, %s) ON CONFLICT DO NOTHING",
        (session_id, encrypt_optional(title), datetime.now().strftime("%Y-%m-%d %H:%M"), user_id)
    )
    conn.commit()
    conn.close()
    return session_id


def save_message(session_id: str, role: str, content: str):
    """Saves a single message to the database."""
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute(
        "INSERT INTO messages (session_id, role, content) VALUES (%s, %s, %s)",
        (session_id, role, encrypt_value(content))
    )
    conn.commit()
    conn.close()


def get_all_sessions(user_id: str = None):
    """Retrieves all past chat sessions for the sidebar."""
    conn = get_db_connection()
    cursor = conn.cursor()
    if user_id:
        cursor.execute("SELECT session_id, title, created_at FROM sessions WHERE user_id = %s ORDER BY created_at DESC", (user_id,))
    else:
        cursor.execute("SELECT session_id, title, created_at FROM sessions ORDER BY created_at DESC")
    sessions = cursor.fetchall()
    conn.close()
    return [(sid, decrypt_maybe(title), created) for sid, title, created in sessions]


def get_session_messages(session_id: str):
    """Retrieves all messages for a specific session ID."""
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT id, role, content FROM messages WHERE session_id = %s", (session_id,))
    messages = cursor.fetchall()
    conn.close()
    return [{"id": id, "role": role, "content": decrypt_maybe(content)} for id, role, content in messages]


def update_message(message_id: int, content: str, session_id: str) -> bool:
    """Updates a message's content, scoped to its session. Returns True if updated."""
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute(
        "UPDATE messages SET content = %s WHERE id = %s AND session_id = %s",
        (encrypt_value(content), message_id, session_id),
    )
    updated = cursor.rowcount > 0
    conn.commit()
    conn.close()
    return updated


def delete_message_and_reply(message_id: int, session_id: str) -> bool:
    """Deletes a message and the next AI reply in sequence, scoped to its session.
    Returns True if deleted."""
    conn = get_db_connection()
    cursor = conn.cursor()

    # Get the message, only if it belongs to the expected session (ownership scope)
    cursor.execute(
        "SELECT session_id FROM messages WHERE id = %s AND session_id = %s",
        (message_id, session_id),
    )
    result = cursor.fetchone()
    if not result:
        conn.close()
        return False

    # Get all messages in order to find the next AI reply
    cursor.execute(
        "SELECT id, role FROM messages WHERE session_id = %s ORDER BY id",
        (session_id,)
    )
    messages = cursor.fetchall()
    
    # Find the index of the target message
    target_index = None
    for i, (id, role) in enumerate(messages):
        if id == message_id:
            target_index = i
            break
    
    if target_index is None:
        conn.close()
        return False
    
    # Delete the user message
    cursor.execute("DELETE FROM messages WHERE id = %s", (message_id,))
    
    # Delete the next AI reply if it exists
    if target_index + 1 < len(messages):
        next_id, next_role = messages[target_index + 1]
        if next_role == "assistant":
            cursor.execute("DELETE FROM messages WHERE id = %s", (next_id,))
    
    conn.commit()
    conn.close()
    return True


def delete_session(session_id: str):
    """Deletes a chat session and all associated messages from the database."""
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("DELETE FROM messages WHERE session_id = %s", (session_id,))
    cursor.execute("DELETE FROM sessions WHERE session_id = %s", (session_id,))
    conn.commit()
    conn.close()


def rename_session(session_id: str, new_title: str):
    """Renames the title of a specific chat session in the database."""
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("UPDATE sessions SET title = %s WHERE session_id = %s", (encrypt_optional(new_title), session_id))
    conn.commit()
    conn.close()


def save_lab_result(test_type: str, value: str, unit: str, test_date: str,
                    reference_range: str = None, notes: str = None, user_id: str = None) -> int:
    """Save a lab result with encrypted value. Returns the new row ID."""
    value, unit = canonicalize_lab_value(test_type, value, unit)  # P2-2 choke point
    conn = get_db_connection()
    cursor = conn.cursor()
    encrypted_value = encrypt_value(value)
    cursor.execute(
        """INSERT INTO lab_results (test_type, value, unit, reference_range, test_date, notes, created_at, user_id)
           VALUES (%s, %s, %s, %s, %s, %s, %s, %s) RETURNING id""",
        (test_type, encrypted_value, unit, reference_range, test_date, encrypt_optional(notes),
         datetime.now().strftime("%Y-%m-%d %H:%M"), user_id)
    )
    row_id = cursor.fetchone()[0]
    conn.commit()
    conn.close()
    return row_id


def get_lab_results(test_type: str = None, user_id: str = None):
    """Retrieve lab results with decrypted values. Optional filter by test_type and user_id."""
    conn = get_db_connection()
    cursor = conn.cursor()

    query = "SELECT id, test_type, value, unit, reference_range, test_date, notes, created_at FROM lab_results"
    params = []
    conditions = []

    if user_id:
        conditions.append("user_id = %s")
        params.append(user_id)

    if test_type:
        conditions.append("test_type = %s")
        params.append(test_type)

    if conditions:
        query += " WHERE " + " AND ".join(conditions)

    query += " ORDER BY test_date ASC"

    cursor.execute(query, params)
    rows = cursor.fetchall()
    conn.close()

    results = []
    for r in rows:
        raw_val = r[2]
        if is_encrypted_value(raw_val):
            try:
                decrypted_value = decrypt_value(raw_val)
            except Exception as e:
                print(f"[get_lab_results] Decryption failed for row {r[0]}: {e}")
                decrypted_value = "[decryption error]"
        else:
            decrypted_value = raw_val
        results.append({
            "id": r[0], "test_type": r[1], "value": decrypted_value,
            "unit": r[3], "reference_range": r[4], "test_date": r[5],
            "notes": decrypt_maybe(r[6]), "created_at": r[7]
        })
    return results


def update_lab_result(row_id: int, **kwargs):
    """Update a lab result. Only provided fields are updated."""
    conn = get_db_connection()
    cursor = conn.cursor()
    allowed = {"test_type", "value", "unit", "reference_range", "test_date", "notes"}
    updates = {k: v for k, v in kwargs.items() if k in allowed and v is not None}
    if "value" in updates and "unit" in updates:
        _tt = updates.get("test_type", "")
        updates["value"], updates["unit"] = canonicalize_lab_value(_tt, updates["value"], updates["unit"])
    if "value" in updates:
        updates["value"] = encrypt_value(updates["value"])
    if "notes" in updates:
        updates["notes"] = encrypt_optional(updates["notes"])
    if not updates:
        conn.close()
        return
    set_clause = ", ".join(f"{k} = %s" for k in updates)
    values = list(updates.values()) + [row_id]
    cursor.execute(f"UPDATE lab_results SET {set_clause} WHERE id = %s", values)
    conn.commit()
    conn.close()


def delete_lab_result(row_id: int):
    """Delete a lab result."""
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("DELETE FROM lab_results WHERE id = %s", (row_id,))
    conn.commit()
    conn.close()


def save_treatment(drug_name: str, dosage_mg: int, start_date: str,
                   end_date: str = None, reason_for_change: str = None, user_id: str = None) -> int:
    """Save a treatment record. Returns the new row ID."""
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute(
        """INSERT INTO treatments (drug_name, dosage_mg, start_date, end_date, reason_for_change, created_at, user_id)
           VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING id""",
        (drug_name, dosage_mg, start_date, end_date, encrypt_optional(reason_for_change),
         datetime.now().strftime("%Y-%m-%d %H:%M"), user_id)
    )
    row_id = cursor.fetchone()[0]
    conn.commit()
    conn.close()
    return row_id


def get_treatments(user_id: str = None):
    """Retrieve all treatments ordered by start_date. Optional filter by user_id."""
    conn = get_db_connection()
    cursor = conn.cursor()

    query = "SELECT id, drug_name, dosage_mg, start_date, end_date, reason_for_change FROM treatments"
    params = []

    if user_id:
        query += " WHERE user_id = %s"
        params.append(user_id)

    query += " ORDER BY start_date ASC"

    cursor.execute(query, params)
    rows = cursor.fetchall()
    conn.close()
    return [
        {"id": r[0], "drug_name": r[1], "dosage_mg": r[2], "start_date": r[3],
         "end_date": r[4], "reason_for_change": decrypt_maybe(r[5])}
        for r in rows
    ]


def update_treatment(row_id: int, **kwargs):
    """Update a treatment record."""
    conn = get_db_connection()
    cursor = conn.cursor()
    allowed = {"drug_name", "dosage_mg", "start_date", "end_date", "reason_for_change"}
    updates = {k: v for k, v in kwargs.items() if k in allowed and v is not None}
    if "reason_for_change" in updates:
        updates["reason_for_change"] = encrypt_optional(updates["reason_for_change"])
    if not updates:
        conn.close()
        return
    set_clause = ", ".join(f"{k} = %s" for k in updates)
    values = list(updates.values()) + [row_id]
    cursor.execute(f"UPDATE treatments SET {set_clause} WHERE id = %s", values)
    conn.commit()
    conn.close()


def delete_treatment(row_id: int):
    """Delete a treatment record."""
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("DELETE FROM treatments WHERE id = %s", (row_id,))
    conn.commit()
    conn.close()


def delete_all_lab_data(user_id: str = None):
    """Dashboard RESET for one user: wipe health data and revoke grants.

    NOT account erasure — the users row survives so the login/session stays
    usable (frontend refetches the empty dashboard). Grants are revoked in
    both directions so a caregiver loses access immediately after reset.
    Use delete_account() for full erasure. Unscoped calls are refused.
    """
    if not user_id:
        raise ValueError("delete_all_lab_data requires a user_id (unscoped wipe refused)")
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT email FROM users WHERE user_id = %s", (user_id,))
    row = cursor.fetchone()
    email = row[0] if row else None
    # supporter_messages FK-references access_grants: delete them first.
    cursor.execute(
        "DELETE FROM supporter_messages WHERE patient_id = %s OR caregiver_user_id = %s OR sender_user_id = %s",
        (user_id, user_id, user_id),
    )
    cursor.execute("DELETE FROM access_grants WHERE patient_id = %s", (user_id,))
    if email:
        cursor.execute("DELETE FROM access_grants WHERE caregiver_email = %s", (email,))
    cursor.execute("DELETE FROM lab_results WHERE user_id = %s", (user_id,))
    cursor.execute("DELETE FROM treatments WHERE user_id = %s", (user_id,))
    cursor.execute("DELETE FROM user_settings WHERE user_id = %s", (user_id,))
    cursor.execute("DELETE FROM checkup_records WHERE user_id = %s", (user_id,))
    cursor.execute("DELETE FROM checkup_reminders WHERE user_id = %s", (user_id,))
    cursor.execute("SELECT session_id FROM sessions WHERE user_id = %s", (user_id,))
    session_ids = [row[0] for row in cursor.fetchall()]
    if session_ids:
        placeholders = ','.join(['%s'] * len(session_ids))
        cursor.execute(f"DELETE FROM messages WHERE session_id IN ({placeholders})", session_ids)
    cursor.execute("DELETE FROM sessions WHERE user_id = %s", (user_id,))
    conn.commit()
    conn.close()


def delete_account(user_id: str):
    """Full account erasure: grants (both directions), all user data, users row last."""
    if not user_id:
        raise ValueError("delete_account requires a user_id")
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT email FROM users WHERE user_id = %s", (user_id,))
    row = cursor.fetchone()
    email = row[0] if row else None
    # supporter_messages FK-references access_grants: delete them first.
    cursor.execute(
        "DELETE FROM supporter_messages WHERE patient_id = %s OR caregiver_user_id = %s OR sender_user_id = %s",
        (user_id, user_id, user_id),
    )
    cursor.execute("DELETE FROM access_grants WHERE patient_id = %s", (user_id,))
    if email:
        cursor.execute("DELETE FROM access_grants WHERE caregiver_email = %s", (email,))
    cursor.execute("SELECT session_id FROM sessions WHERE user_id = %s", (user_id,))
    session_ids = [r[0] for r in cursor.fetchall()]
    if session_ids:
        placeholders = ','.join(['%s'] * len(session_ids))
        cursor.execute(f"DELETE FROM messages WHERE session_id IN ({placeholders})", session_ids)
    cursor.execute("DELETE FROM sessions WHERE user_id = %s", (user_id,))
    cursor.execute("DELETE FROM lab_results WHERE user_id = %s", (user_id,))
    cursor.execute("DELETE FROM treatments WHERE user_id = %s", (user_id,))
    cursor.execute("DELETE FROM checkup_records WHERE user_id = %s", (user_id,))
    cursor.execute("DELETE FROM checkup_reminders WHERE user_id = %s", (user_id,))
    cursor.execute("DELETE FROM user_settings WHERE user_id = %s", (user_id,))
    cursor.execute("DELETE FROM users WHERE user_id = %s", (user_id,))
    conn.commit()
    conn.close()


def compute_milestones(user_id: str = None) -> list:
    """Compute milestones from the full BCR-ABL1 history.

    For each threshold: ``achieved``/``achieved_date``/``value_at_achievement``
    reflect the FIRST result at or below the threshold (retained even if a
    later result rises above it); ``currently_achieved`` reflects the latest
    parseable result; ``lost`` is True when achieved before but not currently.
    Unparseable/censored rows are skipped for dating (censored numeric forms
    like "<0.0032" parse to their numeric bound).
    """
    from lab_values import parse_lab_numeric

    results = get_lab_results(test_type="bcr_abl1", user_id=user_id)
    if not results:
        return []

    milestones_def = [
        ("ccyr", 1.0, "Complete Cytogenetic Response"),
        ("mmr", 0.1, "Major Molecular Response"),
        ("mr4", 0.01, "MR4"),
        ("mr4_5", 0.0032, "MR4.5"),
    ]

    # Chronological, parseable rows only: (test_date, raw_value, numeric)
    parsed = []
    for r in sorted(results, key=lambda x: str(x["test_date"])):
        num = parse_lab_numeric(r.get("value"))
        if num is not None:
            parsed.append((r["test_date"], r.get("value"), num))

    latest_num = parsed[-1][2] if parsed else None

    output = []
    for milestone_type, threshold, _label in milestones_def:
        first = next((p for p in parsed if p[2] <= threshold), None)
        achieved = first is not None
        currently = latest_num is not None and latest_num <= threshold
        output.append({
            "milestone_type": milestone_type,
            "achieved": achieved,
            "achieved_date": first[0] if first else None,
            "value_at_achievement": first[1] if first else None,
            "currently_achieved": currently,
            "lost": achieved and not currently,
        })
    return output


def save_checkup_record(checkup_date: str, doctor_advice: str = None,
                        medications_bought: str = None, medication_cost: str = None,
                        user_id: str = None) -> int:
    """Save a checkup record. Returns the new row ID."""
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute(
        """INSERT INTO checkup_records (checkup_date, doctor_advice, medications_bought, medication_cost, created_at, user_id)
           VALUES (%s, %s, %s, %s, %s, %s) RETURNING id""",
        (checkup_date, encrypt_optional(doctor_advice), encrypt_optional(medications_bought), encrypt_optional(medication_cost),
         datetime.now().strftime("%Y-%m-%d %H:%M"), user_id)
    )
    row_id = cursor.fetchone()[0]
    conn.commit()
    conn.close()
    return row_id


def get_checkup_records(user_id: str = None):
    """Retrieve all checkup records. Optional filter by user_id."""
    conn = get_db_connection()
    cursor = conn.cursor()
    if user_id:
        cursor.execute("SELECT id, checkup_date, doctor_advice, medications_bought, medication_cost, created_at FROM checkup_records WHERE user_id = %s ORDER BY checkup_date DESC", (user_id,))
    else:
        cursor.execute("SELECT id, checkup_date, doctor_advice, medications_bought, medication_cost, created_at FROM checkup_records ORDER BY checkup_date DESC")
    rows = cursor.fetchall()
    conn.close()
    return [
        {"id": r[0], "checkup_date": r[1], "doctor_advice": decrypt_maybe(r[2]),
         "medications_bought": decrypt_maybe(r[3]), "medication_cost": decrypt_maybe(r[4]), "created_at": r[5]}
        for r in rows
    ]


def update_checkup_record(record_id: int, checkup_date: str = None,
                          doctor_advice: str = None, medications_bought: str = None,
                          medication_cost: str = None):
    """Update a checkup record."""
    conn = get_db_connection()
    cursor = conn.cursor()
    updates = {}
    if checkup_date is not None:
        updates["checkup_date"] = checkup_date
    if doctor_advice is not None:
        updates["doctor_advice"] = encrypt_optional(doctor_advice)
    if medications_bought is not None:
        updates["medications_bought"] = encrypt_optional(medications_bought)
    if medication_cost is not None:
        updates["medication_cost"] = encrypt_optional(medication_cost)
    if updates:
        set_clause = ", ".join(f"{k} = %s" for k in updates)
        cursor.execute(f"UPDATE checkup_records SET {set_clause} WHERE id = %s", (*updates.values(), record_id))
    conn.commit()
    conn.close()


def delete_checkup_record(record_id: int):
    """Delete a checkup record."""
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("DELETE FROM checkup_records WHERE id = %s", (record_id,))
    conn.commit()
    conn.close()


def get_setting(key: str, user_id: str = None) -> str | None:
    """Get a user setting by key. Optional filter by user_id."""
    conn = get_db_connection()
    cursor = conn.cursor()
    if user_id:
        cursor.execute("SELECT value FROM user_settings WHERE key = %s AND user_id = %s", (key, user_id))
    else:
        cursor.execute("SELECT value FROM user_settings WHERE key = %s", (key,))
    row = cursor.fetchone()
    conn.close()
    return row[0] if row else None


def save_setting(key: str, value: str, user_id: str = None):
    """Save or update a user setting.

    Sensitive keys (the per-user Gemini API key) are encrypted here, at the
    DB layer, exactly once — callers must pass plaintext.
    """
    if key == "gemini_api_key" and value is not None:
        value = encrypt_value(value)
    conn = get_db_connection()
    cursor = conn.cursor()
    if user_id:
        cursor.execute(
            "INSERT INTO user_settings (key, value, user_id) VALUES (%s, %s, %s) ON CONFLICT (key, user_id) DO UPDATE SET value = EXCLUDED.value",
            (key, value, user_id)
        )
    else:
        cursor.execute(
            "INSERT INTO user_settings (key, value) VALUES (%s, %s) ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value",
            (key, value)
        )
    conn.commit()
    conn.close()


def save_checkup_reminder(reminder_date: str, bring_items: str, user_id: str) -> int:
    """Save a checkup reminder. Returns the new row ID."""
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute(
        "INSERT INTO checkup_reminders (reminder_date, bring_items, created_at, user_id) VALUES (%s, %s, %s, %s) RETURNING id",
        (reminder_date, encrypt_optional(bring_items), datetime.now().strftime("%Y-%m-%d %H:%M"), user_id)
    )
    row_id = cursor.fetchone()[0]
    conn.commit()
    conn.close()
    return row_id


def get_checkup_reminders(user_id: str) -> list:
    """Retrieve all checkup reminders for a user."""
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute(
        "SELECT id, reminder_date, bring_items, created_at FROM checkup_reminders WHERE user_id = %s ORDER BY reminder_date ASC",
        (user_id,)
    )
    rows = cursor.fetchall()
    conn.close()
    return [{"id": id, "reminder_date": rd, "bring_items": decrypt_maybe(bi), "created_at": ca} for id, rd, bi, ca in rows]


def update_checkup_reminder(reminder_id: int, reminder_date: str, bring_items: str) -> bool:
    """Update a checkup reminder. Returns True if updated."""
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute(
        "UPDATE checkup_reminders SET reminder_date = %s, bring_items = %s WHERE id = %s",
        (reminder_date, encrypt_optional(bring_items), reminder_id)
    )
    updated = cursor.rowcount > 0
    conn.commit()
    conn.close()
    return updated


def delete_checkup_reminder(reminder_id: int) -> bool:
    """Delete a checkup reminder. Returns True if deleted."""
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("DELETE FROM checkup_reminders WHERE id = %s", (reminder_id,))
    deleted = cursor.rowcount > 0
    conn.commit()
    conn.close()
    return deleted


def cleanup_expired_reminders() -> int:
    """Delete all reminders where reminder_date is in the past. Returns count deleted."""
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("DELETE FROM checkup_reminders WHERE reminder_date < CURRENT_DATE::text")
    count = cursor.rowcount
    conn.commit()
    conn.close()
    return count


def migrate_checkup_settings():
    """Migrate next_checkup_date and next_checkup_bring_items from user_settings to checkup_reminders.

    Idempotent without a marker row: migrated source rows are deleted, so
    later runs find nothing to do. (A global marker can't live in
    user_settings: user_id is PK/NOT NULL and FK-references users.)
    """
    conn = get_db_connection()
    cursor = conn.cursor()

    # Get all users with checkup settings
    cursor.execute("SELECT user_id, value FROM user_settings WHERE key = 'next_checkup_date' AND value != ''")
    rows = cursor.fetchall()
    
    for user_id, checkup_date in rows:
        # Get bring items for this user
        cursor.execute("SELECT value FROM user_settings WHERE key = 'next_checkup_bring_items' AND user_id = %s", (user_id,))
        bring_row = cursor.fetchone()
        bring_items = bring_row[0] if bring_row else ''
        
        # Insert into checkup_reminders
        cursor.execute(
            "INSERT INTO checkup_reminders (reminder_date, bring_items, created_at, user_id) VALUES (%s, %s, %s, %s)",
            (checkup_date, encrypt_optional(bring_items), datetime.now().strftime("%Y-%m-%d %H:%M"), user_id)
        )
        
        # Delete old keys
        cursor.execute("DELETE FROM user_settings WHERE key IN ('next_checkup_date', 'next_checkup_bring_items') AND user_id = %s", (user_id,))


    conn.commit()
    conn.close()
