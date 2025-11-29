"""
Migration script to add content column to reports table.
Run this script to update your existing database schema.
"""

import os
import sys
from pathlib import Path

# Add parent directory to path to import database service
sys.path.insert(0, str(Path(__file__).parent.parent))

from services.database_service import get_db_connection

def run_migration():
    """Run the migration to add content column to reports table."""
    print("Starting migration: Adding content column to reports table...")
    
    try:
        with get_db_connection() as conn:
            with conn.cursor() as cursor:
                # Add content column if it doesn't exist
                print("Adding content column...")
                cursor.execute("""
                    ALTER TABLE reports ADD COLUMN IF NOT EXISTS content TEXT;
                """)
                
                # Create index for faster queries
                print("Creating index...")
                cursor.execute("""
                    CREATE INDEX IF NOT EXISTS idx_reports_phone_created 
                    ON reports(phone_number, created_at DESC);
                """)
                
                # Commit the transaction
                conn.commit()
                
                print("✓ Migration completed successfully!")
                print("\nNext steps:")
                print("1. Sync existing reports using the 'Sync Reports' button in the UI")
                print("2. Or reports will be automatically updated when viewed")
                
                return True
                
    except Exception as e:
        print(f"✗ Migration failed: {str(e)}")
        import traceback
        traceback.print_exc()
        return False


if __name__ == "__main__":
    success = run_migration()
    sys.exit(0 if success else 1)

