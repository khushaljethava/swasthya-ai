-- PostgreSQL Schema for SwasthyaAI Admin Dashboard

-- Admin Users Table
CREATE TABLE IF NOT EXISTS admin_users (
    id SERIAL PRIMARY KEY,
    email VARCHAR(255) UNIQUE NOT NULL,
    password_hash VARCHAR(255) NOT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    is_active BOOLEAN DEFAULT TRUE
);

-- Call Records Table (to store call data from webhook)
CREATE TABLE IF NOT EXISTS call_records (
    id SERIAL PRIMARY KEY,
    phone_number VARCHAR(20) NOT NULL,
    call_id VARCHAR(255) UNIQUE,
    stream_id VARCHAR(255),
    direction VARCHAR(20) NOT NULL, -- 'inbound' or 'outbound'
    status VARCHAR(50) NOT NULL, -- 'active', 'completed', 'failed', etc.
    from_number VARCHAR(20),
    to_number VARCHAR(20),
    transcript_text TEXT,
    message_count INTEGER DEFAULT 0,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- Reports Table (to track generated reports)
CREATE TABLE IF NOT EXISTS reports (
    id SERIAL PRIMARY KEY,
    phone_number VARCHAR(20) NOT NULL,
    filename VARCHAR(255) NOT NULL,
    file_path TEXT NOT NULL,
    content TEXT, -- Store markdown content directly in database for fast retrieval
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- Analysis Results Table (to store AI analysis results with editable fields)
CREATE TABLE IF NOT EXISTS analysis_results (
    id SERIAL PRIMARY KEY,
    phone_number VARCHAR(20) NOT NULL,
    call_id VARCHAR(255),
    analysis_data JSONB NOT NULL, -- Full analysis JSON
    status VARCHAR(50) DEFAULT 'pending', -- 'pending', 'analyzed', 'reviewed', 'finalized'
    is_edited BOOLEAN DEFAULT FALSE,
    edited_by INTEGER REFERENCES admin_users(id),
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    analyzed_at TIMESTAMP,
    reviewed_at TIMESTAMP
);

-- Create indexes for better query performance
CREATE INDEX IF NOT EXISTS idx_call_records_phone_number ON call_records(phone_number);
CREATE INDEX IF NOT EXISTS idx_call_records_status ON call_records(status);
CREATE INDEX IF NOT EXISTS idx_call_records_direction ON call_records(direction);
CREATE INDEX IF NOT EXISTS idx_call_records_created_at ON call_records(created_at);
CREATE INDEX IF NOT EXISTS idx_reports_phone_number ON reports(phone_number);
CREATE INDEX IF NOT EXISTS idx_reports_created_at ON reports(created_at);
CREATE INDEX IF NOT EXISTS idx_reports_phone_created ON reports(phone_number, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_analysis_results_phone_number ON analysis_results(phone_number);
CREATE INDEX IF NOT EXISTS idx_analysis_results_status ON analysis_results(status);
CREATE INDEX IF NOT EXISTS idx_analysis_results_created_at ON analysis_results(created_at);
CREATE INDEX IF NOT EXISTS idx_analysis_results_call_id ON analysis_results(call_id);

-- Note: Default admin user should be created using database/create_admin.py
-- This ensures a proper bcrypt password hash is generated
-- Run: python database/create_admin.py

