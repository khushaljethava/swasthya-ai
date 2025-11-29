"""
Database service for PostgreSQL operations.
"""

import os
import psycopg2
from psycopg2.extras import RealDictCursor
from contextlib import contextmanager
from typing import Dict, Any, List, Optional
import bcrypt
from datetime import datetime

# Database configuration
DB_HOST = os.environ.get("DB_HOST", "localhost")
DB_PORT = os.environ.get("DB_PORT", "5432")
DB_NAME = os.environ.get("DB_NAME", "swasthyaai")
DB_USER = os.environ.get("DB_USER", "postgres")
DB_PASSWORD = os.environ.get("DB_PASSWORD", "password")


@contextmanager
def get_db_connection():
    """Get database connection with context manager."""
    conn = psycopg2.connect(
        host=DB_HOST,
        port=DB_PORT,
        database=DB_NAME,
        user=DB_USER,
        password=DB_PASSWORD
    )
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


class DatabaseService:
    """Service for database operations."""
    
    @staticmethod
    def verify_password(plain_password: str, hashed_password: str) -> bool:
        """Verify a password against a hash."""
        return bcrypt.checkpw(plain_password.encode('utf-8'), hashed_password.encode('utf-8'))
    
    @staticmethod
    def hash_password(password: str) -> str:
        """Hash a password."""
        return bcrypt.hashpw(password.encode('utf-8'), bcrypt.gensalt()).decode('utf-8')
    
    @staticmethod
    def authenticate_admin(email: str, password: str) -> Optional[Dict[str, Any]]:
        """Authenticate an admin user."""
        with get_db_connection() as conn:
            with conn.cursor(cursor_factory=RealDictCursor) as cursor:
                cursor.execute(
                    "SELECT id, email, password_hash, is_active FROM admin_users WHERE email = %s",
                    (email,)
                )
                user = cursor.fetchone()
                
                if user and user['is_active']:
                    if DatabaseService.verify_password(password, user['password_hash']):
                        return dict(user)
                return None
    
    @staticmethod
    def upsert_call_record(call_data: Dict[str, Any]) -> int:
        """Insert or update a call record."""
        with get_db_connection() as conn:
            with conn.cursor() as cursor:
                # Extract data
                phone_number = call_data.get('phone_number')
                call_id = call_data.get('call_id')
                stream_id = call_data.get('stream_id')
                direction = call_data.get('direction', 'unknown')
                status = call_data.get('status', 'unknown')
                from_number = call_data.get('from')
                to_number = call_data.get('to')
                transcript_text = call_data.get('transcript', {}).get('full_text', '')
                message_count = call_data.get('transcript', {}).get('message_count', 0)
                
                if call_id:
                    # Update existing record
                    cursor.execute("""
                        UPDATE call_records 
                        SET phone_number = %s, stream_id = %s, direction = %s, 
                            status = %s, from_number = %s, to_number = %s,
                            transcript_text = %s, message_count = %s, updated_at = %s
                        WHERE call_id = %s
                        RETURNING id
                    """, (
                        phone_number, stream_id, direction, status, from_number, to_number,
                        transcript_text, message_count, datetime.now(), call_id
                    ))
                    result = cursor.fetchone()
                    if result:
                        return result[0]
                
                # Insert new record
                cursor.execute("""
                    INSERT INTO call_records 
                    (phone_number, call_id, stream_id, direction, status, from_number, to_number, transcript_text, message_count)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (call_id) DO UPDATE SET
                        phone_number = EXCLUDED.phone_number,
                        stream_id = EXCLUDED.stream_id,
                        direction = EXCLUDED.direction,
                        status = EXCLUDED.status,
                        from_number = EXCLUDED.from_number,
                        to_number = EXCLUDED.to_number,
                        transcript_text = EXCLUDED.transcript_text,
                        message_count = EXCLUDED.message_count,
                        updated_at = CURRENT_TIMESTAMP
                    RETURNING id
                """, (
                    phone_number, call_id, stream_id, direction, status, from_number, to_number,
                    transcript_text, message_count
                ))
                return cursor.fetchone()[0]
    
    @staticmethod
    def save_report(phone_number: str, filename: str, file_path: str, content: str = None) -> int:
        """Save a report record with optional content."""
        with get_db_connection() as conn:
            with conn.cursor() as cursor:
                # If content is not provided, try to read from file
                if content is None and file_path:
                    from pathlib import Path
                    file_path_obj = Path(file_path)
                    if file_path_obj.exists():
                        try:
                            with open(file_path_obj, 'r', encoding='utf-8') as f:
                                content = f.read()
                        except Exception:
                            content = None
                
                cursor.execute("""
                    INSERT INTO reports (phone_number, filename, file_path, content)
                    VALUES (%s, %s, %s, %s)
                    ON CONFLICT DO NOTHING
                    RETURNING id
                """, (phone_number, filename, file_path, content))
                result = cursor.fetchone()
                if result:
                    return result[0]
                # If conflict, return existing id
                cursor.execute("""
                    SELECT id FROM reports 
                    WHERE phone_number = %s AND filename = %s
                """, (phone_number, filename))
                existing = cursor.fetchone()
                if existing:
                    # Update content if provided
                    if content:
                        cursor.execute("""
                            UPDATE reports 
                            SET content = %s, updated_at = CURRENT_TIMESTAMP
                            WHERE id = %s
                        """, (content, existing[0]))
                    return existing[0]
                return None
    
    @staticmethod
    def get_analytics() -> Dict[str, Any]:
        """Get analytics data for dashboard."""
        with get_db_connection() as conn:
            with conn.cursor(cursor_factory=RealDictCursor) as cursor:
                # Total calls
                cursor.execute("SELECT COUNT(*) as count FROM call_records")
                total_calls = cursor.fetchone()['count']
                
                # Active calls
                cursor.execute("SELECT COUNT(*) as count FROM call_records WHERE status = 'active'")
                active_calls = cursor.fetchone()['count']
                
                # Total patients (unique phone numbers)
                cursor.execute("SELECT COUNT(DISTINCT phone_number) as count FROM call_records")
                total_patients = cursor.fetchone()['count']
                
                # Total reports
                cursor.execute("SELECT COUNT(*) as count FROM reports")
                total_reports = cursor.fetchone()['count']
                
                # Calls by status
                cursor.execute("""
                    SELECT status as name, COUNT(*) as value 
                    FROM call_records 
                    GROUP BY status
                """)
                calls_by_status = [dict(row) for row in cursor.fetchall()]
                
                # Calls by direction
                cursor.execute("""
                    SELECT direction as name, COUNT(*) as value 
                    FROM call_records 
                    GROUP BY direction
                """)
                calls_by_direction = [dict(row) for row in cursor.fetchall()]
                
                # Recent calls (last 10)
                cursor.execute("""
                    SELECT phone_number, direction, status, created_at as timestamp
                    FROM call_records
                    ORDER BY created_at DESC
                    LIMIT 10
                """)
                recent_calls = [dict(row) for row in cursor.fetchall()]
                
                return {
                    'total_calls': total_calls,
                    'active_calls': active_calls,
                    'total_patients': total_patients,
                    'total_reports': total_reports,
                    'calls_by_status': calls_by_status,
                    'calls_by_direction': calls_by_direction,
                    'recent_calls': recent_calls
                }
    
    @staticmethod
    def get_reports(limit: int = 100, offset: int = 0, phone_number: str = None) -> Dict[str, Any]:
        """Get reports with pagination support."""
        with get_db_connection() as conn:
            with conn.cursor(cursor_factory=RealDictCursor) as cursor:
                # Build query with optional phone_number filter
                base_query = """
                    SELECT id, phone_number, filename, created_at, updated_at
                    FROM reports
                """
                count_query = "SELECT COUNT(*) as total FROM reports"
                params = []
                
                if phone_number:
                    base_query += " WHERE phone_number = %s"
                    count_query += " WHERE phone_number = %s"
                    params.append(phone_number)
                
                base_query += " ORDER BY created_at DESC LIMIT %s OFFSET %s"
                params.extend([limit, offset])
                
                # Get total count
                cursor.execute(count_query, params[:1] if phone_number else [])
                total = cursor.fetchone()['total']
                
                # Get reports
                cursor.execute(base_query, params)
                reports = [dict(row) for row in cursor.fetchall()]
                
                return {
                    "reports": reports,
                    "total": total,
                    "limit": limit,
                    "offset": offset,
                    "has_more": (offset + limit) < total
                }
    
    @staticmethod
    def sync_reports_from_filesystem(results_folder: str) -> Dict[str, Any]:
        """Sync report files from filesystem to database, including content."""
        from pathlib import Path
        import re
        from datetime import datetime
        
        results_path = Path(results_folder)
        if not results_path.exists():
            return {"synced": 0, "errors": [], "message": "Results folder does not exist"}
        
        synced = 0
        updated = 0
        errors = []
        
        # Pattern to match report filenames: phone_number_timestamp.json or phone_number_timestamp.md (legacy)
        pattern_json = re.compile(r'^(\d+)_(\d{8}_\d{6})\.json$')
        pattern_md = re.compile(r'^(\d+)_(\d{8}_\d{6})\.md$')
        
        # Process JSON files first (new format)
        for file_path in results_path.glob("*.json"):
            try:
                filename = file_path.name
                match = pattern_json.match(filename)
                
                if not match:
                    continue
                
                phone_number = match.group(1)
                timestamp_str = match.group(2)
                
                # Read file content
                try:
                    with open(file_path, 'r', encoding='utf-8') as f:
                        content = f.read()
                except Exception as e:
                    errors.append(f"Error reading {filename}: {str(e)}")
                    continue
                
                # Parse timestamp from filename
                try:
                    file_timestamp = datetime.strptime(timestamp_str, "%Y%m%d_%H%M%S")
                except ValueError:
                    # If timestamp parsing fails, use file modification time
                    file_timestamp = datetime.fromtimestamp(file_path.stat().st_mtime)
                
                # Check if report already exists in database
                with get_db_connection() as conn:
                    with conn.cursor() as cursor:
                        cursor.execute("""
                            SELECT id, content FROM reports 
                            WHERE phone_number = %s AND filename = %s
                        """, (phone_number, filename))
                        
                        existing = cursor.fetchone()
                        
                        if existing:
                            # Update content if it's missing or different
                            if not existing[1] or existing[1] != content:
                                cursor.execute("""
                                    UPDATE reports 
                                    SET content = %s, updated_at = CURRENT_TIMESTAMP
                                    WHERE id = %s
                                """, (content, existing[0]))
                                updated += 1
                            continue
                        
                        # Insert new report with content
                        cursor.execute("""
                            INSERT INTO reports (phone_number, filename, file_path, content, created_at)
                            VALUES (%s, %s, %s, %s, %s)
                        """, (phone_number, filename, str(file_path), content, file_timestamp))
                        
                        synced += 1
            except Exception as e:
                errors.append(f"Error syncing {file_path.name}: {str(e)}")
        
        # Process legacy markdown files
        for file_path in results_path.glob("*.md"):
            try:
                filename = file_path.name
                match = pattern_md.match(filename)
                
                if not match:
                    continue
                
                phone_number = match.group(1)
                timestamp_str = match.group(2)
                
                # Read file content
                try:
                    with open(file_path, 'r', encoding='utf-8') as f:
                        content = f.read()
                except Exception as e:
                    errors.append(f"Error reading {filename}: {str(e)}")
                    continue
                
                # Parse timestamp from filename
                try:
                    file_timestamp = datetime.strptime(timestamp_str, "%Y%m%d_%H%M%S")
                except ValueError:
                    # If timestamp parsing fails, use file modification time
                    file_timestamp = datetime.fromtimestamp(file_path.stat().st_mtime)
                
                # Check if report already exists in database
                with get_db_connection() as conn:
                    with conn.cursor() as cursor:
                        cursor.execute("""
                            SELECT id, content FROM reports 
                            WHERE phone_number = %s AND filename = %s
                        """, (phone_number, filename))
                        
                        existing = cursor.fetchone()
                        
                        if existing:
                            # Update content if it's missing or different
                            if not existing[1] or existing[1] != content:
                                cursor.execute("""
                                    UPDATE reports 
                                    SET content = %s, updated_at = CURRENT_TIMESTAMP
                                    WHERE id = %s
                                """, (content, existing[0]))
                                updated += 1
                            continue
                        
                        # Insert new report with content
                        cursor.execute("""
                            INSERT INTO reports (phone_number, filename, file_path, content, created_at)
                            VALUES (%s, %s, %s, %s, %s)
                        """, (phone_number, filename, str(file_path), content, file_timestamp))
                        
                        synced += 1
            except Exception as e:
                errors.append(f"Error syncing {file_path.name}: {str(e)}")
        
        return {
            "synced": synced,
            "updated": updated,
            "errors": errors,
            "message": f"Synced {synced} new reports and updated {updated} existing reports from filesystem"
        }
    
    @staticmethod
    def get_report_content(phone_number: str, report_id: int = None) -> Optional[Dict[str, Any]]:
        """Get report content from database."""
        with get_db_connection() as conn:
            with conn.cursor(cursor_factory=RealDictCursor) as cursor:
                if report_id:
                    cursor.execute("""
                        SELECT id, phone_number, filename, content, created_at
                        FROM reports
                        WHERE id = %s
                    """, (report_id,))
                else:
                    # Get the most recent report for this phone number
                    cursor.execute("""
                        SELECT id, phone_number, filename, content, created_at
                        FROM reports
                        WHERE phone_number = %s
                        ORDER BY created_at DESC
                        LIMIT 1
                    """, (phone_number,))
                
                result = cursor.fetchone()
                if result:
                    return dict(result)
                return None
    
    @staticmethod
    def save_analysis_result(phone_number: str, call_id: Optional[str], analysis_data: Dict[str, Any]) -> int:
        """Save or update analysis result."""
        import json
        with get_db_connection() as conn:
            with conn.cursor() as cursor:
                # Check if result exists for this phone_number/call_id
                if call_id:
                    cursor.execute("""
                        SELECT id FROM analysis_results 
                        WHERE phone_number = %s AND call_id = %s
                    """, (phone_number, call_id))
                else:
                    cursor.execute("""
                        SELECT id FROM analysis_results 
                        WHERE phone_number = %s 
                        ORDER BY created_at DESC LIMIT 1
                    """, (phone_number,))
                
                existing = cursor.fetchone()
                
                if existing:
                    # Update existing
                    cursor.execute("""
                        UPDATE analysis_results 
                        SET analysis_data = %s, status = 'analyzed', 
                            analyzed_at = CURRENT_TIMESTAMP, updated_at = CURRENT_TIMESTAMP
                        WHERE id = %s
                        RETURNING id
                    """, (json.dumps(analysis_data), existing[0]))
                    return cursor.fetchone()[0]
                else:
                    # Insert new
                    cursor.execute("""
                        INSERT INTO analysis_results 
                        (phone_number, call_id, analysis_data, status, analyzed_at)
                        VALUES (%s, %s, %s, 'analyzed', CURRENT_TIMESTAMP)
                        RETURNING id
                    """, (phone_number, call_id, json.dumps(analysis_data)))
                    return cursor.fetchone()[0]
    
    @staticmethod
    def update_analysis_result(result_id: int, analysis_data: Dict[str, Any], edited_by: Optional[int] = None) -> bool:
        """Update analysis result (for admin edits)."""
        import json
        with get_db_connection() as conn:
            with conn.cursor() as cursor:
                cursor.execute("""
                    UPDATE analysis_results 
                    SET analysis_data = %s, is_edited = TRUE, 
                        edited_by = %s, status = 'reviewed',
                        reviewed_at = CURRENT_TIMESTAMP, updated_at = CURRENT_TIMESTAMP
                    WHERE id = %s
                """, (json.dumps(analysis_data), edited_by, result_id))
                return cursor.rowcount > 0
    
    @staticmethod
    def get_analysis_result(phone_number: str, call_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
        """Get analysis result for a phone number."""
        import json
        with get_db_connection() as conn:
            with conn.cursor(cursor_factory=RealDictCursor) as cursor:
                if call_id:
                    cursor.execute("""
                        SELECT id, phone_number, call_id, analysis_data, status, 
                               is_edited, edited_by, created_at, updated_at, analyzed_at, reviewed_at
                        FROM analysis_results 
                        WHERE phone_number = %s AND call_id = %s
                        ORDER BY created_at DESC LIMIT 1
                    """, (phone_number, call_id))
                else:
                    cursor.execute("""
                        SELECT id, phone_number, call_id, analysis_data, status, 
                               is_edited, edited_by, created_at, updated_at, analyzed_at, reviewed_at
                        FROM analysis_results 
                        WHERE phone_number = %s
                        ORDER BY created_at DESC LIMIT 1
                    """, (phone_number,))
                
                result = cursor.fetchone()
                if result:
                    data = dict(result)
                    # Parse JSONB to dict
                    if isinstance(data['analysis_data'], str):
                        data['analysis_data'] = json.loads(data['analysis_data'])
                    return data
                return None
    
    @staticmethod
    def get_all_analysis_results(limit: int = 100) -> List[Dict[str, Any]]:
        """Get all analysis results."""
        import json
        with get_db_connection() as conn:
            with conn.cursor(cursor_factory=RealDictCursor) as cursor:
                cursor.execute("""
                    SELECT id, phone_number, call_id, analysis_data, status, 
                           is_edited, created_at, updated_at, analyzed_at
                    FROM analysis_results
                    ORDER BY created_at DESC
                    LIMIT %s
                """, (limit,))
                results = []
                for row in cursor.fetchall():
                    data = dict(row)
                    # Parse JSONB to dict
                    if isinstance(data['analysis_data'], str):
                        data['analysis_data'] = json.loads(data['analysis_data'])
                    results.append(data)
                return results
    
    @staticmethod
    def get_analysis_result_by_id(result_id: int) -> Optional[Dict[str, Any]]:
        """Get analysis result by ID."""
        import json
        with get_db_connection() as conn:
            with conn.cursor(cursor_factory=RealDictCursor) as cursor:
                cursor.execute("""
                    SELECT id, phone_number, call_id, analysis_data, status, 
                           is_edited, edited_by, created_at, updated_at, analyzed_at, reviewed_at
                    FROM analysis_results 
                    WHERE id = %s
                """, (result_id,))
                
                result = cursor.fetchone()
                if result:
                    data = dict(result)
                    # Parse JSONB to dict
                    if isinstance(data['analysis_data'], str):
                        data['analysis_data'] = json.loads(data['analysis_data'])
                    return data
                return None

