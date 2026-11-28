// Production-Grade Declarative Jenkins Pipeline for FastAPI Blog
// Features:
//  - Dual triggers: Nightly 2:00 AM full regression (cron) + real-time GitHub Push
//  - Parallel Static Quality (Ruff) & SAST Security (Bandit) gates
//  - Reversible Alembic PostgreSQL migration check (upgrade -> downgrade -> upgrade)
//  - Pytest API/DB/S3 suite (JUnit XML, Allure JSON, Coverage XML/HTML, Flaky retries, OTel)
//  - Real Chromium Playwright E2E suite (W3C traceparent, JUnit XML, Allure, Failure Screenshots)
//  - HMAC-SHA256 ingestion into SentinelQA Intelligence Platform
//  - Rich Jenkins dashboards (JUnit Trends, Allure, Coverage HTML) + Nightly HTML Email Digest

pipeline {
    agent any

    options {
        timestamps()
        timeout(time: 25, unit: 'MINUTES')
        disableConcurrentBuilds()
        buildDiscarder(logRotator(numToKeepStr: '30', artifactNumToKeepStr: '15'))
    }

    triggers {
        // Automatic Nightly Full Regression at ~2:00 AM every night
        cron('H 2 * * *')
        // Real-time build on GitHub push webhooks (if configured)
        githubPush()
    }

    parameters {
        choice(
            name: 'RUN_MODE',
            choices: ['ci_full', 'nightly_regression', 'api_only', 'e2e_only'],
            description: 'Select test scope: ci_full (all stages), nightly_regression (full + email), api_only, or e2e_only'
        )
        booleanParam(
            name: 'ENABLE_FLAKY_RETRIES',
            defaultValue: true,
            description: 'Enable pytest-rerunfailures (--reruns 2) to detect flaky tests automatically'
        )
        booleanParam(
            name: 'PUSH_TO_SENTINELQA',
            defaultValue: true,
            description: 'Stream signed JUnit XML, OTel spans/logs, and Git diff to SentinelQA Dashboard'
        )
        booleanParam(
            name: 'SEND_EMAIL_REPORT',
            defaultValue: false,
            description: 'Send HTML build digest email via Email Extension plugin (always attempted on nightly_regression)'
        )
        string(
            name: 'NOTIFY_EMAIL',
            defaultValue: '',
            description: 'Optional recipient email(s) comma-separated (falls back to Jenkins default recipients if blank)'
        )
    }

    environment {
        // Isolated PostgreSQL test database (never touches production blog or SentinelQA DB)
        TEST_DATABASE_URL = 'postgresql+psycopg://bloguser:blogpass@127.0.0.1:5433/test_blog'
        DATABASE_URL      = 'postgresql+psycopg://bloguser:blogpass@127.0.0.1:5433/test_blog'
        SECRET_KEY        = 'jenkins-ci-ephemeral-test-secret-key'
        S3_BUCKET_NAME    = 'test-bucket'
        S3_REGION         = 'us-east-1'
        PW_HEADLESS       = 'true'
        SENTINELQA_API_URL = 'http://127.0.0.1:8000/api/v1'
        SENTINELQA_UI_URL  = 'http://localhost:5173'
    }

    stages {
        stage('1. Workspace Prep & Dependency Sync') {
            steps {
                script {
                    // Tag nightly cron builds cleanly in SentinelQA
                    def isCron = currentBuild.getBuildCauses('hudson.triggers.TimerTrigger$TimerTriggerCause').size() > 0
                    env.IS_NIGHTLY = (isCron || params.RUN_MODE == 'nightly_regression') ? 'true' : 'false'
                    env.SENTINELQA_ENV = (env.IS_NIGHTLY == 'true') ? 'nightly-regression' : 'jenkins-ci'
                    echo "Build #${env.BUILD_NUMBER} | Mode=${params.RUN_MODE} | Nightly=${env.IS_NIGHTLY} | Env=${env.SENTINELQA_ENV}"
                }
                bat '''
                    if exist reports rmdir /s /q reports
                    if exist allure-results rmdir /s /q allure-results
                    mkdir reports
                    mkdir allure-results
                    uv --version
                    uv sync --dev
                '''
            }
        }

        stage('2. Static Quality & Security Gates') {
            parallel {
                stage('Ruff Code Lint') {
                    steps {
                        bat '''
                            uv run ruff check . --exclude alembic/versions --output-format=concise
                        '''
                    }
                }
                stage('Bandit SAST Security Scan') {
                    steps {
                        bat '''
                            uv run bandit -ll -r auth.py config.py database.py email_utils.py image_utils.py main.py models.py routers schemas.py scripts -f json -o reports\\bandit-report.json
                            uv run bandit -ll -q -r auth.py config.py database.py email_utils.py image_utils.py main.py models.py routers schemas.py scripts
                        '''
                    }
                }
            }
        }

        stage('3. Alembic Migration Reversibility Gate') {
            steps {
                bat '''
                    uv run python scripts\\reset_test_db.py
                    uv run alembic upgrade head
                    uv run alembic downgrade base
                    uv run alembic upgrade head
                    uv run alembic current
                '''
            }
        }

        stage('4. API, PostgreSQL, S3 & HTML Test Suite') {
            when {
                expression { params.RUN_MODE != 'e2e_only' }
            }
            steps {
                catchError(buildResult: 'FAILURE', stageResult: 'FAILURE') {
                    script {
                        def rerunFlag = params.ENABLE_FLAKY_RETRIES ? '--reruns 2 --reruns-delay 1' : ''
                        withEnv(['OTEL_OUTPUT_FILE=reports/otel-api.json']) {
                            bat "uv run pytest -m \"not e2e\" -v ${rerunFlag} --junitxml=reports\\junit-api.xml --alluredir=allure-results --cov=. --cov-report=term-missing --cov-report=xml:reports\\coverage.xml --cov-report=html:reports\\cov-html"
                        }
                    }
                }
            }
        }

        stage('5. Playwright Chromium Browser E2E Suite') {
            when {
                expression { params.RUN_MODE != 'api_only' }
            }
            steps {
                catchError(buildResult: 'FAILURE', stageResult: 'FAILURE') {
                    script {
                        def rerunFlag = params.ENABLE_FLAKY_RETRIES ? '--reruns 1 --reruns-delay 2' : ''
                        withEnv(['OTEL_OUTPUT_FILE=reports/otel-e2e.json']) {
                            bat "uv run playwright install chromium"
                            bat "uv run pytest -m e2e -v ${rerunFlag} --junitxml=reports\\junit-e2e.xml --alluredir=allure-results"
                        }
                    }
                }
            }
        }
    }

    post {
        always {
            // 1. Native Jenkins JUnit Pass/Fail Trend Charts
            junit allowEmptyResults: true, testResults: 'reports\\junit-*.xml'

            // 2. Archive all generated test, coverage, security, OTel & screenshot artifacts
            archiveArtifacts artifacts: 'reports/**, allure-results/**', allowEmptyArchive: true, fingerprint: true

            // 3. Publish Allure Interactive Report & Coverage HTML (graceful if plugin not yet configured)
            script {
                try {
                    allure includeProperties: false, jdk: '', results: [[path: 'allure-results']]
                } catch (Exception e) {
                    echo "[Info] Allure plugin step skipped (configure Allure Commandline in Global Tools if desired): ${e.message}"
                }

                try {
                    if (fileExists('reports/cov-html/index.html')) {
                        publishHTML(target: [
                            allowMissing: true,
                            alwaysLinkToLastBuild: true,
                            keepAll: true,
                            reportDir: 'reports/cov-html',
                            reportFiles: 'index.html',
                            reportName: 'Pytest Coverage Report'
                        ])
                    }
                } catch (Exception e) {
                    echo "[Info] HTML Publisher step skipped (install htmlpublisher plugin to view Coverage HTML in sidebar): ${e.message}"
                }

                // 4. Push signed JUnit XML, correlated OTel traces/logs & Git diff to SentinelQA
                //    (and always generate reports/build-summary.html for the nightly HTML email)
                def sentinelPushed = false
                if (params.PUSH_TO_SENTINELQA) {
                    try {
                        withCredentials([
                            string(credentialsId: 'SENTINELQA_ORG_ID', variable: 'SENTINELQA_ORG_ID'),
                            string(credentialsId: 'SENTINELQA_PROJECT_ID', variable: 'SENTINELQA_PROJECT_ID'),
                            string(credentialsId: 'SENTINELQA_INTEGRATION_ID', variable: 'SENTINELQA_INTEGRATION_ID'),
                            string(credentialsId: 'SENTINELQA_HMAC_SECRET', variable: 'SENTINELQA_HMAC_SECRET')
                        ]) {
                            bat 'uv run python scripts\\push_to_sentinelqa.py'
                            sentinelPushed = true
                        }
                    } catch (Exception e) {
                        echo "[SentinelQA] Credentials not yet added in Jenkins (add SENTINELQA_ORG_ID, SENTINELQA_PROJECT_ID, SENTINELQA_INTEGRATION_ID, SENTINELQA_HMAC_SECRET as Secret Text): ${e.message}"
                    }
                }
                if (!sentinelPushed) {
                    bat 'uv run python scripts\\push_to_sentinelqa.py'
                }

                // 5. Nightly / Failure Rich HTML Email Notification (Email Extension Plugin)
                def shouldEmail = (env.IS_NIGHTLY == 'true') || params.SEND_EMAIL_REPORT || (currentBuild.currentResult != 'SUCCESS')
                def recipient = params.NOTIFY_EMAIL?.trim() ?: '$DEFAULT_RECIPIENTS'
                if (shouldEmail) {
                    try {
                        def statusColor = currentBuild.currentResult == 'SUCCESS' ? '#10b981' : '#f43f5e'
                        def summaryTable = fileExists('reports/build-summary.html') ? readFile('reports/build-summary.html') : ''
                        def emailBody = """
                        <div style="font-family:Segoe UI,Arial,sans-serif;max-width:720px;margin:0 auto;border:1px solid #e2e8f0;border-radius:10px;overflow:hidden;">
                          <div style="background:${statusColor};color:#ffffff;padding:18px 24px;">
                            <h2 style="margin:0;">FastAPI Blog CI — ${currentBuild.currentResult}</h2>
                            <p style="margin:4px 0 0;font-size:13px;">Build #${env.BUILD_NUMBER} · Mode: ${params.RUN_MODE} · Env: ${env.SENTINELQA_ENV}</p>
                          </div>
                          <div style="padding:20px 24px;color:#1e293b;font-size:14px;">
                            <p><strong>Branch:</strong> ${env.GIT_BRANCH ?: 'main'}<br/>
                               <strong>Commit:</strong> <code>${env.GIT_COMMIT ?: 'n/a'}</code><br/>
                               <strong>Duration:</strong> ${currentBuild.durationString.replace(' and counting', '')}</p>
                            ${summaryTable}
                            <p style="margin-top:18px;">
                              <a href="${env.BUILD_URL}" style="background:#0f172a;color:#fff;padding:10px 14px;border-radius:6px;text-decoration:none;margin-right:8px;">Open Jenkins Build</a>
                              <a href="${env.BUILD_URL}allure" style="background:#6366f1;color:#fff;padding:10px 14px;border-radius:6px;text-decoration:none;margin-right:8px;">Allure Report</a>
                              <a href="${env.BUILD_URL}Pytest_20Coverage_20Report/" style="background:#0284c7;color:#fff;padding:10px 14px;border-radius:6px;text-decoration:none;margin-right:8px;">Coverage HTML</a>
                              <a href="${env.SENTINELQA_UI_URL}" style="background:#10b981;color:#fff;padding:10px 14px;border-radius:6px;text-decoration:none;">SentinelQA AI Triage</a>
                            </p>
                          </div>
                        </div>
                        """
                        emailext(
                            to: recipient,
                            subject: "[${currentBuild.currentResult}] FastAPI Blog (${env.SENTINELQA_ENV}) Build #${env.BUILD_NUMBER}",
                            mimeType: 'text/html',
                            body: emailBody,
                            attachLog: currentBuild.currentResult != 'SUCCESS'
                        )
                    } catch (Exception e) {
                        echo "[Info] Email-ext step skipped (configure SMTP under Manage Jenkins -> System -> Extended E-mail Notification): ${e.message}"
                    }
                }
            }
        }
        success {
            echo "Pipeline GREEN — all lint, SAST, Alembic migration, API/S3, and Playwright E2E gates passed."
        }
        failure {
            echo "Pipeline FAILED — inspect Jenkins JUnit/Allure reports and SentinelQA Failure Intelligence (${env.SENTINELQA_UI_URL}) for AI root-cause triage & Jira draft."
        }
    }
}
