"""
Script to create an admin user with a proper password hash.
Usage: python database/create_admin.py
"""

import os
import sys
import bcrypt
import psycopg2
from psycopg2.extras import RealDictCursor

# Database configuration
DB_HOST = os.environ.get("DB_HOST", "localhost")
DB_PORT = os.environ.get("DB_PORT", "5432")
DB_NAME = os.environ.get("DB_NAME", "swasthyaai")
DB_USER = os.environ.get("DB_USER", "postgres")
DB_PASSWORD = os.environ.get("DB_PASSWORD", "password")


def hash_password(password: str) -> str:
    """Generate bcrypt hash for password."""
    return bcrypt.hashpw(password.encode('utf-8'), bcrypt.gensalt()).decode('utf-8')


def create_admin_user(email: str, password: str):
    """Create or update an admin user in the database."""
    try:
        conn = psycopg2.connect(
            host=DB_HOST,
            port=DB_PORT,
            database=DB_NAME,
            user=DB_USER,
            password=DB_PASSWORD
        )
        cursor = conn.cursor(cursor_factory=RealDictCursor)
        
        # Check if user exists
        cursor.execute(
            "SELECT id, email FROM admin_users WHERE email = %s",
            (email,)
        )
        existing_user = cursor.fetchone()
        
        # Generate password hash
        password_hash = hash_password(password)
        
        if existing_user:
            # Update existing user
            cursor.execute(
                "UPDATE admin_users SET password_hash = %s, is_active = TRUE, updated_at = CURRENT_TIMESTAMP WHERE email = %s",
                (password_hash, email)
            )
            print(f"✓ Updated admin user: {email}")
        else:
            # Create new user
            cursor.execute(
                "INSERT INTO admin_users (email, password_hash, is_active) VALUES (%s, %s, TRUE)",
                (email, password_hash)
            )
            print(f"✓ Created admin user: {email}")
        
        conn.commit()
        cursor.close()
        conn.close()
        
        print(f"\nAdmin user credentials:")
        print(f"  Email: {email}")
        print(f"  Password: {password}")
        print(f"\nYou can now login with these credentials!")
        
    except psycopg2.OperationalError as e:
        print(f"✗ Database connection error: {e}")
        print(f"\nPlease ensure:")
        print(f"  1. PostgreSQL is running")
        print(f"  2. Database '{DB_NAME}' exists")
        print(f"  3. Database credentials are correct")
        print(f"\nYou can initialize the database first by running:")
        print(f"  python database/init_db.py")
        sys.exit(1)
    except Exception as e:
        print(f"✗ Error creating admin user: {e}")
        sys.exit(1)


if __name__ == "__main__":
    import getpass
    
    print("=" * 50)
    print("SwasthyaAI Admin User Creator")
    print("=" * 50)
    print()
    
    # Get email
    email = input("Enter admin email (default: admin@swasthyaai.com): ").strip()
    if not email:
        email = "admin@swasthyaai.com"
    
    # Get password
    password = getpass.getpass("Enter admin password (default: admin123): ").strip()
    if not password:
        password = "admin123"
        print("Using default password: admin123")
    
    print()
    create_admin_user(email, password)

