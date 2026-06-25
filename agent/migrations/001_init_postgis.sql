-- Migration: Initialize PostGIS schema for AI WebGIS Agent
-- Version: 001
-- Date: 2026-05-20

-- Ensure PostGIS extension is available
CREATE EXTENSION IF NOT EXISTS postgis;

-- ============================================================
-- Table: uploaded_datasets
-- Stores metadata for user-uploaded GeoJSON datasets
-- ============================================================
CREATE TABLE uploaded_datasets (
    upload_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    dataset_id VARCHAR(64) UNIQUE NOT NULL,
    layer_id VARCHAR(64) NOT NULL,
    name VARCHAR(255) NOT NULL,
    description TEXT,
    geometry_type VARCHAR(32) NOT NULL,  -- point/line/polygon/mixed
    original_filename VARCHAR(255),
    source_url VARCHAR(512),
    feature_count INTEGER NOT NULL,
    bounds BOX2D,
    style JSONB,
    created_at TIMESTAMP DEFAULT NOW(),
    updated_at TIMESTAMP DEFAULT NOW()
);

-- ============================================================
-- Table: dataset_features
-- Stores individual features with geometry for both static and uploaded datasets
-- Note: No foreign key constraint since dataset_id can reference either
--       static_datasets or uploaded_datasets
-- ============================================================
CREATE TABLE dataset_features (
    feature_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    dataset_id VARCHAR(64) NOT NULL,
    properties JSONB,
    geom GEOMETRY(Geometry, 4326) NOT NULL
);

-- Spatial index for geometry queries
CREATE INDEX idx_features_geom ON dataset_features USING GIST(geom);
-- Index for dataset_id lookups
CREATE INDEX idx_features_dataset ON dataset_features(dataset_id);

-- ============================================================
-- Table: static_datasets
-- Stores metadata for pre-loaded static datasets (optional)
-- ============================================================
CREATE TABLE static_datasets (
    dataset_id VARCHAR(64) PRIMARY KEY,
    layer_id VARCHAR(64) NOT NULL,
    name VARCHAR(255) NOT NULL,
    description TEXT,
    geometry_type VARCHAR(32) NOT NULL,
    source_url VARCHAR(512),
    file_path VARCHAR(512),
    bounds BOX2D,
    style JSONB,
    aliases JSONB  -- Array of aliases: ["加载海淀区边界", "海淀区边界", "haidian boundary"]
);

-- ============================================================
-- Indexes for common queries
-- ============================================================
CREATE INDEX idx_uploaded_datasets_created_at ON uploaded_datasets(created_at DESC);
CREATE INDEX idx_uploaded_datasets_name ON uploaded_datasets(name);

-- ============================================================
-- Update timestamp trigger
-- ============================================================
CREATE OR REPLACE FUNCTION update_updated_at_column()
RETURNS TRIGGER AS $$
BEGIN
    NEW.updated_at = NOW();
    RETURN NEW;
END;
$$ language 'plpgsql';

CREATE TRIGGER update_uploaded_datasets_updated_at
    BEFORE UPDATE ON uploaded_datasets
    FOR EACH ROW
    EXECUTE FUNCTION update_updated_at_column();