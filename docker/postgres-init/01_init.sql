-- Exécuté automatiquement au premier démarrage du conteneur PostgreSQL
CREATE DATABASE metabase OWNER smartgrid;          -- base applicative de Metabase
\connect smartgrid
CREATE SCHEMA IF NOT EXISTS staging AUTHORIZATION smartgrid;  -- couche 2
CREATE SCHEMA IF NOT EXISTS dw      AUTHORIZATION smartgrid;  -- couche 3
CREATE SCHEMA IF NOT EXISTS mart    AUTHORIZATION smartgrid;  -- couche 4
