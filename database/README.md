# Database Setup for SwasthyaAI

## Quick Setup

### 1. Initialize Database Schema

```bash
python database/init_db.py
```

This will:
- Create the database if it doesn't exist
- Create all required tables (admin_users, call_records, reports)
- Set up indexes for performance

### 2. Create Admin User

```bash
python database/create_admin.py
```

This will prompt you for:
- Email (default: admin@swasthyaai.com)
- Password (default: admin123)

Or you can run it non-interactively by modifying the script.

## Manual Setup

### Using SQL

```sql
-- Connect to PostgreSQL
psql -U postgres

-- Create database
CREATE DATABASE swasthyaai;

-- Connect to database
\c swasthyaai

-- Run schema
\i database/schema.sql

-- Create admin user (generate hash first using Python)
-- See create_admin.py for password hashing
```

### Using Python

```python
from services.database_service import DatabaseService
import bcrypt

# Generate password hash
password = "your_password"
hashed = bcrypt.hashpw(password.encode('utf-8'), bcrypt.gensalt()).decode('utf-8')

# Insert into database (using psycopg2 or your preferred method)
```

## Default Credentials

After running `create_admin.py` with defaults:
- **Email**: admin@swasthyaai.com
- **Password**: admin123

**⚠️ Change these in production!**

## Database Tables

### admin_users
- Stores admin user credentials
- Fields: id, email, password_hash, is_active, created_at, updated_at

### call_records
- Stores call data from webhooks
- Fields: id, phone_number, call_id, stream_id, direction, status, from_number, to_number, transcript_text, message_count, timestamps

### reports
- Tracks generated clinical reports
- Fields: id, phone_number, filename, file_path, timestamps

## Troubleshooting

### Connection Errors
- Check PostgreSQL is running: `pg_isready`
- Verify credentials in environment variables or script
- Check firewall/network settings

### Table Already Exists
- The schema uses `CREATE TABLE IF NOT EXISTS`, so it's safe to run multiple times
- Admin user creation uses `ON CONFLICT DO NOTHING` or updates existing

### Password Hash Issues
- Always use `bcrypt` to generate hashes
- Never store plain text passwords
- Use `database/create_admin.py` to ensure proper hashing

## Environment Variables

Set these in your `.env` file or environment:

```bash
DB_HOST=localhost
DB_PORT=5432
DB_NAME=swasthyaai
DB_USER=postgres
DB_PASSWORD=your_password
```

