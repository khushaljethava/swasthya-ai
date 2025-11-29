-- Migration script to add content column to reports table
-- Run this if you have an existing database

-- Add content column if it doesn't exist
ALTER TABLE reports ADD COLUMN IF NOT EXISTS content TEXT;

-- Create index for faster queries
CREATE INDEX IF NOT EXISTS idx_reports_phone_created ON reports(phone_number, created_at DESC);

-- Update existing reports with content from filesystem (optional)
-- This will be done automatically when reports are synced or viewed

