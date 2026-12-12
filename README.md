PULSEBOARD
==========

A multi-tenant website uptime monitoring platform built with Python, FastAPI, PostgreSQL, Redis and Celery.

PulseBoard allows users to monitor website availability, track response times, manage incidents, receive webhook alerts and publish public status pages.

PROJECT FEATURES
================

1. AUTHENTICATION AND MULTI-TENANCY

- User registration and login.
- JWT-based authentication.
- Password hashing.
- Workspace-based tenant isolation.
- Admin and member roles.
- Workspace plan management.

2. WEBSITE MONITORING

- Create, view, update and delete monitors.
- Support for HTTP GET and HEAD requests.
- Configurable check intervals and request timeouts.
- Configurable expected HTTP status codes.
- Manual check-now functionality.
- Monitor states: unknown, up and down.
- Monitoring history and response-time analytics.

3. SUBSCRIPTION PLAN LIMITS

Plan       Maximum Monitors       Minimum Check Interval
Free       3                      60 seconds
Pro        20                     30 seconds

These are application-level plan limits. Real payment processing and subscription billing are not implemented.

4. INCIDENT MANAGEMENT

- An incident opens after three consecutive monitoring failures.
- Successful checks reset the consecutive failure count.
- An open incident is resolved when the monitor recovers.
- Database constraints prevent multiple open incidents for the same monitor.

5. ALERTS AND NOTIFICATIONS

- Discord webhook alert channels.
- Notifications when incidents open and resolve.
- Alert delivery history.
- Duplicate successful alert prevention.
- Retry handling with exponential backoff.
- Webhook URL validation.

6. PUBLIC STATUS PAGES

- Public HTML status pages.
- Public JSON status endpoints.
- Monitor visibility controls.
- 24-hour, 7-day and 30-day uptime statistics.
- Redis caching with cache invalidation when public monitor data changes.

7. MONITORING AND OBSERVABILITY

- Prometheus API metrics.
- Grafana integration.
- NGINX reverse proxy.
- API health endpoint.
- Security response headers.


TECHNOLOGY STACK
================

Backend: Python, FastAPI
Database: PostgreSQL 16
ORM: SQLAlchemy
Database Migrations: Alembic
Authentication: JWT and Argon2 password hashing
Background Tasks: Celery
Message Broker: Redis 7
Caching: Redis
HTTP Requests: HTTPX
Monitoring Metrics: Prometheus
Dashboards: Grafana
Reverse Proxy: NGINX
Containerization: Docker and Docker Compose
Testing: Pytest and pytest-cov


SYSTEM ARCHITECTURE
===================

PulseBoard uses a distributed background-processing architecture.

Client
  |
  v
NGINX Reverse Proxy
  |
  v
FastAPI Application
  |
  +------ PostgreSQL
  |
  +------ Redis
  |
  +------ Prometheus
             |
             v
           Grafana


BACKGROUND MONITORING WORKFLOW
==============================

PulseBoard uses Celery Worker and Celery Beat to execute monitoring tasks asynchronously.

1. Celery Beat triggers the monitor dispatcher every 10 seconds.
2. The dispatcher selects active monitors whose next check time is due.
3. PostgreSQL SELECT FOR UPDATE SKIP LOCKED prevents concurrent dispatchers from claiming the same rows.
4. The dispatcher updates the next check time and queues monitoring tasks.
5. Celery workers execute HTTP checks against configured websites.
6. Monitoring results are saved in PostgreSQL.
7. The monitor state machine updates monitor states and manages incidents.
8. Alert tasks deliver Discord webhook notifications when incidents open or resolve.

The dispatcher processes batches of up to 100 monitors.

SCHEDULED CLEANUP
-----------------

Celery Beat also schedules a daily cleanup task at midnight UTC.

Monitoring results older than 30 days are deleted.


DATABASE DESIGN
===============

PulseBoard uses SQLAlchemy models with Alembic-managed database migrations.

Database Tables:

1. users
   Stores user accounts and password hashes.

2. workspaces
   Stores tenant and plan information.

3. memberships
   Stores user-to-workspace relationships and roles.

4. monitors
   Stores website monitoring configuration and current state.

5. monitor_results
   Stores individual monitoring check results.

6. incidents
   Stores outage and recovery records.

7. alert_channels
   Stores workspace webhook configurations.

8. alert_log
   Stores alert delivery attempts and outcomes.


TENANT ISOLATION
----------------

Each workspace owns its monitors, monitoring results, incidents and alert channels.

Authenticated workspace operations use the X-Workspace-ID request header.

The backend verifies workspace membership and role permissions before allowing access.

Monitoring results also contain a workspace ID, allowing analytics and history queries to enforce tenant boundaries.


IMPORTANT DATABASE DESIGN DECISIONS
-----------------------------------

- A unique constraint prevents duplicate user/workspace memberships.
- A partial unique index permits only one unresolved incident per monitor.
- Monitoring history is associated with both monitor and workspace.
- SKIP LOCKED supports concurrent monitor dispatch without multiple dispatchers claiming the same monitor.
- Alembic manages schema changes through versioned migrations.


UPTIME CALCULATION
==================

PulseBoard calculates uptime using successful monitoring checks divided by total monitoring checks within the selected time window.

Formula:

Uptime Percentage = (Successful Checks / Total Checks) * 100

The application calculates:

- 24-hour uptime.
- 7-day uptime.
- 30-day uptime.

The API returns total checks, successful checks, failed checks and uptime percentage.

If no checks exist in a time window, the uptime percentage is returned as null.


API OVERVIEW
============

Interactive API documentation is available through Swagger UI.

API Prefix             Functionality

/auth                  Registration, login and current-user information
/workspace             Workspace membership and plan management
/monitors              Monitor CRUD, manual checks, history and analytics
/incidents             Incident listing and details
/alert-channels        Webhook channel management
/status                Public HTML and JSON status pages
/health                Application health check
/metrics               Prometheus application metrics


LOCAL SETUP
===========

PREREQUISITES
-------------

- Docker
- Docker Compose
- Git

STEP 1: CLONE THE REPOSITORY AND CONFIGURE ENVIRONMENT VARIABLES

git clone https://github.com/vineelkoushik/PulseBoard.git
cd PulseBoard
cp .env.example .env

Review .env and configure a secure JWT secret. Keep environment files and credentials private.

The example environment file contains the required application settings:

DATABASE_URL=postgresql+psycopg://pulseboard:pulseboard@db:5432/pulseboard
REDIS_URL=redis://redis:6379/0
JWT_SECRET=replace-this-with-a-random-secret
ENV=development
CORS_ORIGINS=http://localhost:5173

STEP 2: BUILD AND START THE SERVICES

docker compose up --build -d

This starts the API, PostgreSQL, Redis, Celery Worker, Celery Beat, Prometheus, Grafana and NGINX.

STEP 3: APPLY DATABASE MIGRATIONS

docker compose exec api alembic upgrade head

The database schema is now initialized.


APPLICATION URLS
================

FastAPI:                  http://localhost:8000
Swagger UI:               http://localhost:8000/docs
ReDoc:                    http://localhost:8000/redoc
Health Check:             http://localhost:8000/health
Prometheus:               http://localhost:9090
Grafana:                  http://localhost:3000
NGINX Reverse Proxy:      http://localhost:8081

The NGINX configuration blocks external access to /metrics.

Prometheus scrapes the API metrics internally.


SECURITY
========

PulseBoard includes several application-level security controls:

- JWT secret validation.
- Argon2 password hashing.
- Login rate limiting using Redis.
- Workspace membership and role validation.
- Tenant-scoped database queries.
- Monitor URL validation to reject localhost, private and non-public IP destinations.
- DNS resolution checks to identify unsafe monitor destinations.
- Discord webhook hostname and HTTPS validation.
- HTTP redirects disabled for monitoring and webhook requests.
- CORS restricted to configured origins.
- Security response headers.
- NGINX blocks public access to the metrics endpoint.
- Production configuration rejects known default JWT secrets.

SECURITY LIMITATION
-------------------

DNS validation and the subsequent HTTP connection are separate operations.

DNS rebinding and time-of-check/time-of-use risks require additional network-level protections in a production environment.


TESTING
=======

PulseBoard uses Pytest for automated testing.

Run the complete test suite:

pytest -v

Measure application code coverage:

pytest --cov=app --cov-report=term-missing


LATEST RECORDED TEST RESULTS
---------------------------

Tests passed:                       132
Tests failed:                         0
Application statements measured:  1,011
Uncovered statements:                68
Code coverage:                       93%

These are the results of the recorded test run during development. Coverage percentages can change as the codebase evolves.


PRODUCTION CONFIGURATION
========================

The repository includes a separate compose.prod.yaml configuration.

It defines:

- FastAPI application service.
- Celery Worker and Beat.
- PostgreSQL with persistent storage.
- Redis with append-only persistence.
- Prometheus.
- Grafana.
- NGINX reverse proxy.

Production environment variables are supplied through .env.production, which must remain private.

The production Compose configuration is prepared, but deployment to a live server, domain configuration and HTTPS setup are still pending.


KNOWN LIMITATIONS
=================

- The application currently targets a single-server deployment setup.
- Multi-region monitoring is not implemented.
- Real subscription billing is not implemented.
- Alert delivery currently supports Discord webhooks.
- Production deployment and HTTPS configuration are pending.
- A React dashboard/frontend is planned as a subsequent development phase.


PROJECT GOALS
=============

PulseBoard was built to demonstrate practical backend engineering concepts, including:

- REST API development with FastAPI.
- Multi-tenant application architecture.
- Authentication and authorization.
- Relational database design.
- Asynchronous background processing.
- Distributed task scheduling.
- Transaction locking and concurrency control.
- Incident lifecycle management.
- Webhook delivery and retries.
- SSRF protection.
- Caching and cache invalidation.
- Automated testing and observability.


LICENSE
=======

This project is currently maintained as a personal portfolio and learning project.