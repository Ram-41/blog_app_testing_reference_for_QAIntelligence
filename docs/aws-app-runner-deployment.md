# AWS App Runner Production Deployment Runbook (`fastapi_blog`)

This step-by-step guide walks through every single AWS click and setting to deploy `fastapi_blog` on **AWS App Runner + Amazon ECR + Amazon RDS (PostgreSQL) + Amazon S3** with zero guesswork.

## Architecture (All in Region `ap-south-1` — Asia Pacific Mumbai)

```text
GitHub Push -> Jenkins CI (Ruff + Bandit + 105 Tests + >=85% Cov)
            -> Docker Build (linux/amd64) -> Amazon ECR (fastapi-blog:latest)
            -> AWS App Runner (Auto-Deploy, Auto-HTTPS, Auto-Scale, CloudWatch Logs)
                  |-- VPC Connector --> Amazon RDS PostgreSQL (private, SSL required)
                  |-- IAM Instance Role --> Amazon S3 (fp-blog-uploads/profile_pics/*)
                  |-- SMTP TLS --> Mailtrap / Amazon SES (password reset emails)
```

> **Rule #0 (Prevent the #1 Mistake):** Verify the top-right AWS Console region dropdown says **Asia Pacific (Mumbai) `ap-south-1`** before EVERY step below. Your S3 bucket (`fp-blog-uploads`) is already in `ap-south-1`.

---

## Step 0: Prerequisites on Your Machine (One-Time)

1. Install **Docker Desktop** (running) and **AWS CLI v2**:
   ```powershell
   docker --version
   aws --version
   ```
2. Configure AWS CLI with an IAM user (never use the AWS root user):
   ```powershell
   aws configure
   # Default region name: ap-south-1
   # Default output format: json
   aws sts get-caller-identity
   ```
3. Set up a **$20 AWS Billing Alert** (*AWS Billing and Cost Management -> Budgets -> Create budget -> Cost budget*) so you never burn through AWS credits unexpectedly.

---

## Step 1: Create the Amazon ECR Repository (Docker Registry)

1. Open **Amazon ECR** (`ap-south-1`) -> **Repositories** -> **Create repository**.
2. Settings:
   - **Visibility**: `Private`
   - **Repository name**: `fastapi-blog`
   - **Tag immutability**: `Mutable` *(required so we can update `:latest` for App Runner auto-deploy)*
   - **Scan on push**: Enabled (free basic vulnerability scanning)
3. Click **Create repository**. Copy the **Repository URI** (looks like `<ACCOUNT_ID>.dkr.ecr.ap-south-1.amazonaws.com/fastapi-blog`).

### Build & Push Your First Image from PowerShell
From `c:\Users\kanna\Documents\fastapi_blog`:

```powershell
$AWS_REGION = "ap-south-1"
$AWS_ACCOUNT_ID = (aws sts get-caller-identity --query Account --output text).Trim()
$ECR_REGISTRY = "$AWS_ACCOUNT_ID.dkr.ecr.$AWS_REGION.amazonaws.com"
$ECR_URI = "$ECR_REGISTRY/fastapi-blog"

# 1. Authenticate Docker to ECR
aws ecr get-login-password --region $AWS_REGION | docker login --username AWS --password-stdin $ECR_REGISTRY

# 2. Build production linux/amd64 image (standard single-arch manifest required by App Runner)
docker build --platform linux/amd64 --provenance=false --sbom=false -t "${ECR_URI}:v1" -t "${ECR_URI}:latest" .

# 3. Push to ECR
docker push "${ECR_URI}:v1"
docker push "${ECR_URI}:latest"
```

---

## Step 2: Create Security Groups (Prevents VPC / DB Timeout Mistakes)

1. Open **EC2** (`ap-south-1`) -> **Network & Security -> Security Groups**.
2. **Create Security Group #1 (for App Runner VPC Connector)**:
   - Name: `fastapi-blog-apprunner-sg`
   - Description: `App Runner outbound VPC connector for FastAPI Blog`
   - VPC: Select your **default VPC**
   - Inbound rules: *(leave empty)*
   - Outbound rules: Default (`All traffic` -> `0.0.0.0/0`)
   - Click **Create security group**.
3. **Create Security Group #2 (for RDS PostgreSQL)**:
   - Name: `fastapi-blog-rds-sg`
   - Description: `Allow PostgreSQL 5432 only from FastAPI Blog App Runner`
   - VPC: Select the **same default VPC**
   - Inbound rules -> **Add rule**:
     - Type: `PostgreSQL` (Port `5432`)
     - Source: **Custom** -> select **`fastapi-blog-apprunner-sg`** *(NOT `0.0.0.0/0`!)*
   - Click **Create security group**.

---

## Step 3: Create Managed PostgreSQL on Amazon RDS

1. Open **Amazon RDS** (`ap-south-1`) -> **Databases** -> **Create database**.
2. Choose these exact settings to keep costs minimal (~$12–$15/mo or Free Tier eligible):
   - **Creation method**: `Standard create`
   - **Engine**: `PostgreSQL` (latest PostgreSQL 16.x)
   - **Templates**: `Free tier` *(if eligible)* or `Dev/Test`
   - **Availability and durability**: `Single-AZ DB instance` *(do NOT pick Multi-AZ unless you want 2x cost)*
   - **DB instance identifier**: `fastapi-blog-db`
   - **Master username**: `blogadmin`
   - **Master password**: Use **letters and numbers ONLY** (20+ chars, e.g. `BlogProd2026Secure99`).
     > **Silly-Mistake Guard:** Avoid `@`, `#`, `:`, `/`, `%`, `?` in the DB password so it never breaks the `DATABASE_URL` URI parser!
   - **Instance configuration**: Burstable classes -> `db.t4g.micro` (cheapest, plenty for FastAPI Blog)
   - **Storage**: `gp3`, `20 GiB`, uncheck *Enable storage autoscaling* (or cap at 30 GiB)
   - **Connectivity**:
     - VPC: **Same default VPC** as Step 2
     - **Public access**: `No` *(private & secure!)*
     - **VPC security group**: Choose existing -> select **`fastapi-blog-rds-sg`** (remove `default`)
   - **Additional configuration** (expand this section!):
     - **Initial database name**: `blog` *(IMPORTANT: if you leave this blank, RDS does NOT create a `blog` database!)*
     - Uncheck *Enable automated backups* or set retention to `1–7 days` as preferred
     - Uncheck *Enable Performance Insights* if minimizing credit spend
3. Click **Create database** and wait ~5 minutes until Status = **Available**.
4. Click `fastapi-blog-db` -> copy the **Endpoint** (looks like `fastapi-blog-db.xxxxxxxx.ap-south-1.rds.amazonaws.com`).
5. Assemble your `DATABASE_URL` (note `+psycopg` and `?sslmode=require`!):
   ```text
   postgresql+psycopg://blogadmin:<YOUR_RDS_PASSWORD>@<YOUR_RDS_ENDPOINT>:5432/blog?sslmode=require
   ```

---

## Step 4: Create the App Runner IAM Instance Role for S3 (Zero Static Keys!)

Your app's `image_utils.py` automatically uses the App Runner IAM Role when `S3_ACCESS_KEY_ID` / `S3_SECRET_ACCESS_KEY` are omitted.

1. Open **IAM** -> **Roles** -> **Create role**.
2. **Trusted entity type**: `Custom trust policy`. Paste:
   ```json
   {
     "Version": "2012-10-17",
     "Statement": [
       {
         "Effect": "Allow",
         "Principal": {
           "Service": "tasks.apprunner.amazonaws.com"
         },
         "Action": "sts:AssumeRole"
       }
     ]
   }
   ```
   > **Silly-Mistake Guard:** Notice the principal is `tasks.apprunner.amazonaws.com` (runtime container role), NOT `build.apprunner.amazonaws.com` (ECR pull role).
3. Click **Next** -> skip managed policies -> **Next**.
4. **Role name**: `FastAPIBlogAppRunnerInstanceRole` -> **Create role**.
5. Open `FastAPIBlogAppRunnerInstanceRole` -> **Permissions -> Add permissions -> Create inline policy -> JSON**:
   ```json
   {
     "Version": "2012-10-17",
     "Statement": [
       {
         "Sid": "ProfilePicsS3Access",
         "Effect": "Allow",
         "Action": [
           "s3:PutObject",
           "s3:DeleteObject",
           "s3:GetObject"
         ],
         "Resource": "arn:aws:s3:::fp-blog-uploads/profile_pics/*"
       }
     ]
   }
   ```
6. Name it `FastAPIBlogS3ProfilePicsPolicy` -> **Create policy**.

*(Also double-check your S3 bucket `fp-blog-uploads` has public read for `profile_pics/*` if avatars are loaded directly from `https://fp-blog-uploads.s3.ap-south-1.amazonaws.com/profile_pics/...` as configured in `models.py`.)*

---

## Step 5: Create & Deploy the AWS App Runner Service

1. Open **AWS App Runner** (`ap-south-1`) -> **Create service**.

### 5.1 Source & Deployment
- **Repository type**: `Container registry`
- **Provider**: `Amazon ECR`
- **Container image URI**: Browse -> select `fastapi-blog` -> tag `latest`
- **Deployment trigger**: `Automatic` *(every push to `fastapi-blog:latest` auto-deploys!)*
- **ECR access role**: `Create new service role` (default name `AppRunnerECRAccessRole`) -> click **Next**.

### 5.2 Configure Service
- **Service name**: `fastapi-blog`
- **Virtual CPU & memory**: `0.25 vCPU` & `0.5 GB` *(or `0.5 vCPU / 1 GB` — starts at ~$5–$10/mo)*
- **Port**: `8000`
- **Environment variables** (click **Add environment variable** for each):

| Key | Value | Notes |
| --- | --- | --- |
| `DATABASE_URL` | `postgresql+psycopg://blogadmin:<PW>@<RDS_ENDPOINT>:5432/blog?sslmode=require` | Must include `+psycopg` and `?sslmode=require` |
| `SECRET_KEY` | *(generate a strong 64-char hex key via `python -c "import secrets; print(secrets.token_hex(32))"`) | Never reuse dev key |
| `S3_BUCKET_NAME` | `fp-blog-uploads` | Matches your existing bucket |
| `S3_REGION` | `ap-south-1` | Matches bucket region |
| `MAIL_SERVER` | `sandbox.smtp.mailtrap.io` (or AWS SES SMTP endpoint) | Same as `.env` or SES |
| `MAIL_PORT` | `2525` (Mailtrap) or `587` (SES) | TLS port |
| `MAIL_USERNAME` | Your SMTP username | |
| `MAIL_PASSWORD` | Your SMTP password | |
| `MAIL_FROM` | `noreply@blog.com` (or verified SES address) | |
| `MAIL_USE_TLS` | `true` | |
| `FRONTEND_URL` | `https://placeholder.awsapprunner.com` | **Update to real App Runner URL in Step 6!** |
| `RUN_MIGRATIONS` | `true` | Auto-runs `alembic upgrade head` on startup |
| `WEB_CONCURRENCY` | `2` | 2 Uvicorn workers |

> **Do NOT add `S3_ACCESS_KEY_ID` or `S3_SECRET_ACCESS_KEY`** — leave them unset so the IAM Instance Role from Step 4 handles S3 securely.

### 5.3 Auto Scaling, Health Check, Security & Networking (Expand Each Section!)
- **Auto scaling**:
  - Min size: `1`, Max size: `2`, Max concurrency: `100`
- **Health check**:
  - Protocol: `HTTP`
  - Path: `/health`
  - Interval: `10` s | Timeout: `5` s | Healthy threshold: `1` | Unhealthy threshold: `5`
- **Security**:
  - **Instance role**: Select **`FastAPIBlogAppRunnerInstanceRole`** *(created in Step 4!)*
- **Networking**:
  - **Outgoing network traffic**: Select **`Custom VPC`**
  - Click **Add new** (VPC Connector):
    - Name: `fastapi-blog-vpc-connector`
    - VPC: Same **default VPC**
    - Subnets: Select at least **2 subnets** in that VPC
    - Security groups: Select **`fastapi-blog-apprunner-sg`** *(created in Step 2!)*
    - Click **Save** and select `fastapi-blog-vpc-connector`.

Click **Next** -> **Review** -> **Create & deploy**!

Wait ~3–5 minutes. You can watch live container startup logs (`[entrypoint] Running Alembic migrations...` -> `Starting Uvicorn...`) right inside App Runner's **Logs -> Application logs** tab!

---

## Step 6: Update `FRONTEND_URL` & Verify Live Deployment

1. Once App Runner status turns **Running**, copy your **Default domain** URL (e.g., `https://xyz123.ap-south-1.awsapprunner.com`).
2. Go to **Configuration -> Edit -> Environment variables** -> update `FRONTEND_URL` to your exact HTTPS URL (no trailing slash) -> **Save changes** (triggers a ~1 min rolling update).
3. Verify all live endpoints:
   ```powershell
   $LIVE = "https://<your-service>.ap-south-1.awsapprunner.com"
   Invoke-RestMethod "$LIVE/health"        # -> {"status": "ok"}
   Invoke-RestMethod "$LIVE/health/ready"  # -> {"status": "ready", "database": "connected"}
   ```
4. Open `$LIVE` in your browser -> Register a user -> Log in -> Create a post -> Upload a profile picture (verifies IAM Role -> S3!) -> Verify CSS/JS load over HTTPS cleanly (no Mixed Content warnings!).

### Optional: Run Your Playwright E2E Suite Against Your Live Cloud App!
```powershell
$env:E2E_BASE_URL = "https://<your-service>.ap-south-1.awsapprunner.com"
uv run pytest -m e2e -v
Remove-Item Env:E2E_BASE_URL
```

---

## Step 7: Connect Jenkins Auto-Deploy (CI -> CD)

Your [Jenkinsfile](../Jenkinsfile) already has **Stage 7 (`Build, Push to Amazon ECR & Deploy to AWS App Runner`)** ready!

1. In AWS IAM -> create a least-privilege IAM user **`jenkins-ecr-pusher`** with inline policy:
   ```json
   {
     "Version": "2012-10-17",
     "Statement": [
       {
         "Effect": "Allow",
         "Action": [
           "ecr:GetAuthorizationToken"
         ],
         "Resource": "*"
       },
       {
         "Effect": "Allow",
         "Action": [
           "ecr:BatchCheckLayerAvailability",
           "ecr:CompleteLayerUpload",
           "ecr:InitiateLayerUpload",
           "ecr:PutImage",
           "ecr:UploadLayerPart",
           "ecr:BatchGetImage"
         ],
         "Resource": "arn:aws:ecr:ap-south-1:*:repository/fastapi-blog"
       }
     ]
   }
   ```
2. Create an Access Key for `jenkins-ecr-pusher` and add two **Secret text** credentials in Jenkins (*Manage Jenkins -> Credentials -> Global*):
   - ID: `AWS_ACCESS_KEY_ID`
   - ID: `AWS_SECRET_ACCESS_KEY`
3. Ensure **Docker** and **AWS CLI** are available in PATH on the Jenkins host.
4. In Jenkins -> **Build with Parameters**:
   - `RUN_MODE`: `ci_full`
   - `DEPLOY_TO_AWS`: `true`
   - `AWS_REGION`: `ap-south-1`
   - `ECR_REPOSITORY`: `fastapi-blog`
   - `APP_RUNNER_URL`: `https://<your-service>.ap-south-1.awsapprunner.com`
5. Jenkins will run **all 6 quality/test gates first** — and **only if 100% pass**, it builds `linux/amd64`, pushes to ECR, triggers App Runner auto-deploy, and checks `/health` + `/health/ready`!

---

## Credit-Saving & Teardown Tips
- **Pause App Runner** when not demoing: *App Runner -> `fastapi-blog` -> Actions -> Pause* (stops compute charges instantly; resume anytime in 1 click).
- **Stop RDS** when not demoing: *RDS -> `fastapi-blog-db` -> Actions -> Stop temporarily* (pauses DB compute for up to 7 days).
- **Avoid NAT Gateways**: App Runner VPC Connector + private RDS needs **zero NAT Gateways** (saving ~$35/mo!).
