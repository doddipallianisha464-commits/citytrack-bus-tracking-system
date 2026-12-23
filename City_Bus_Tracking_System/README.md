# Cloud-Based City Bus Tracking and Alerts System (CityTrack)

## 1. Project Introduction

**CityTrack** is a free, open, responsive full-stack public transportation web application built with **Python Flask**, **HTML/CSS/JavaScript**, **Leaflet (OpenStreetMap)**, and **Amazon Web Services (AWS)**.

Passengers can use the website directly without creating an account, logging in, or making any payments.

- **Local Demo Mode** works immediately out of the box using persistent JSON storage (`instance/demo_data.json`), simulated GPS updates, estimated arrival calculations, and simulated SNS alert logs—no AWS credentials required.
- **AWS Cloud Mode** connects to **Amazon DynamoDB** and **Amazon SNS** using **Boto3** and **AWS IAM roles** (no hardcoded credentials) and is ready for deployment on **Amazon EC2** with **Gunicorn**.

---

## 2. Problem Statement

Commuters in busy cities often do not know where their bus is or when it will reach their stop. This leads to long waiting times, missed buses, and poor journey planning.

CityTrack solves this by providing a scalable platform that receives bus GPS data via REST APIs, calculates estimated arrival times (ETA), persists tracking data in Amazon DynamoDB, and sends email alerts via Amazon SNS.

---

## 3. Project Objectives

- Reduce commuter waiting time by making bus routes, stops, and tracking easily accessible.
- Provide a clean, mobile-friendly public transit portal with no authentication barriers.
- Calculate estimated arrival times using GPS distance and configurable average speed.
- Integrate AWS cloud services (EC2, DynamoDB, SNS, IAM) using least-privilege security.
- Support offline/local demonstration without requiring paid cloud resources.

---

## 4. Main Features

- **Homepage:** Logo, responsive navigation bar, welcome hero, tabbed bus search, popular routes, available buses table, and quick access links.
- **Bus Search:** Search by bus number, source & destination stops (with route-order matching and swap button), or status. Displays clear empty-state messages when no buses match.
- **Bus Route Information:** Ordered timeline of starting stop, intermediate stops, destination, coordinates, and total stop count.
- **Interactive Bus Tracking:** Leaflet + OpenStreetMap map with moving bus marker, route polyline, clickable stop markers, auto-refreshing simulated GPS (clearly marked `DEMO DATA`), pause/resume, and manual step controls.
- **Estimated Arrival Time (ETA):** Haversine distance calculation with configurable average bus speed (`AVG_BUS_SPEED_KMPH`) and clear disclaimer that demo ETAs are estimates.
- **Bus Arrival Alerts:** Email subscription form with validation, duplicate prevention, unsubscribe/delete, cooldown throttling, and simulated SNS logs in demo mode.
- **About Project:** Overview, objectives, architecture flow, tech stack, and DynamoDB schema summary.
- **REST API Ready:** Full CRUD endpoints and `POST /api/tracking/update` ready to receive actual GPS device telemetry.

---

## 5. Technologies Used

| Layer | Technology |
| --- | --- |
| **Frontend** | HTML5, CSS3, JavaScript, Font Awesome Icons |
| **Interactive Map** | Leaflet.js + OpenStreetMap |
| **Backend** | Python 3, Flask, REST APIs |
| **AWS SDK** | Boto3 (Default Credential Provider Chain) |
| **Cloud Services** | Amazon EC2, Amazon DynamoDB, Amazon SNS, AWS IAM |
| **Production Server** | Gunicorn |
| **Local Storage** | Persistent JSON (`instance/demo_data.json`) |

---

## 6. Project Folder Structure

```text
City_Bus_Tracking_System/
├── app.py                  # Complete Flask backend, REST APIs, Demo & AWS layers
├── requirements.txt        # Python dependencies
├── README.md               # Documentation & AWS deployment guide
├── .gitignore              # Ignores secrets, .env, .venv, cache files
├── .env.example            # Non-secret environment variable template
├── templates/
│   ├── index.html          # Homepage
│   ├── buses.html          # Bus search & results
│   ├── routes.html         # Route details & stop timeline
│   ├── tracking.html       # Interactive map & ETA tracker
│   ├── alerts.html         # Email arrival alert subscriptions & logs
│   └── about.html          # Project & AWS architecture overview
├── static/
│   ├── css/
│   │   └── style.css       # Responsive blue & white design system
│   ├── js/
│   │   ├── script.js       # Shared UI & alerts logic
│   │   └── tracking.js     # Leaflet map & GPS polling controller
│   └── images/
│       └── logo.png        # CityTrack logo icon
└── instance/
    └── demo_data.json      # Persistent local demo dataset
```

---

## 7. Application Architecture

1. **Passenger Browser / Mobile** accesses the Flask web app served over HTTP/HTTPS.
2. **GPS Telemetry Devices** (or the demo simulator) send coordinates to `POST /api/tracking/update`.
3. **Amazon EC2 (Flask + Gunicorn)** validates input, computes ETA using Haversine distance, updates tracking records, and checks active alert subscriptions.
4. **Amazon DynamoDB** stores buses, ordered routes, latest GPS tracking state, and alert subscriptions.
5. **Amazon SNS** emails commuters when their subscribed bus approaches within `ALERT_DISTANCE_THRESHOLD_KM` (throttled by `ALERT_COOLDOWN_MINUTES`).
6. **AWS IAM Instance Profile** grants least-privilege access to DynamoDB and SNS—no access keys or secrets are stored in code.

---

## 8. Installation Instructions (Local)

```powershell
cd City_Bus_Tracking_System
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

On Linux / macOS:

```bash
cd City_Bus_Tracking_System
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

*(Optional)* Copy `.env.example` to `.env` if you want to customize port, speed, or AWS settings.

---

## 9. How to Run Locally

```powershell
python app.py
```

Open your browser and visit:

- **Web App:** `http://127.0.0.1:5000`
- **Health Check:** `http://127.0.0.1:5000/health`
- **Status API:** `http://127.0.0.1:5000/api/status`

---

## 10. Local Demo Mode Explanation

When `APP_MODE=demo` (the default):

- All records are persisted in `instance/demo_data.json` so changes (such as new alert subscriptions) survive application restarts.
- GPS coordinates are **simulated** along realistic city routes and clearly labeled **DEMO DATA**. They are **not** actual live bus locations.
- Arrival times are **estimates** calculated from simulated GPS coordinates and `AVG_BUS_SPEED_KMPH` (default: `28 km/h`).
- Email alerts do **not** send real emails; they are logged locally in `notification_logs` and displayed on the **Alerts** page.
- No AWS credentials or paid AWS resources are needed.

---

## 11. Amazon DynamoDB Table Design

Create these 4 DynamoDB tables (On-Demand billing mode recommended for starter/student projects) in your chosen AWS region (default: `ap-south-1`):

| Table Name (default) | Partition Key (PK) | Sort Key (SK) | Key Attributes |
| --- | --- | --- | --- |
| `CityBus_Buses` | `bus_id` (String) | — | `bus_number`, `source`, `destination`, `status`, `bus_type`, `frequency`, `popular` |
| `CityBus_BusRoutes` | `route_id` (String) | `stop_order` (Number) | `bus_number`, `stop_name`, `latitude`, `longitude` |
| `CityBus_BusTracking` | `bus_id` (String) | — | `bus_number`, `latitude`, `longitude`, `timestamp`, `next_stop`, `speed_kmph`, `status`, `data_source` |
| `CityBus_AlertSubscriptions` | `subscription_id` (String) | — | `email`, `bus_number`, `destination_stop`, `created_at`, `status`, `sns_subscription_arn`, `last_notified_at` |

### AWS CLI Example (Run only after approving AWS costs)

```bash
aws dynamodb create-table --table-name CityBus_Buses \
  --attribute-definitions AttributeName=bus_id,AttributeType=S \
  --key-schema AttributeName=bus_id,KeyType=HASH \
  --billing-mode PAY_PER_REQUEST

aws dynamodb create-table --table-name CityBus_BusRoutes \
  --attribute-definitions AttributeName=route_id,AttributeType=S AttributeName=stop_order,AttributeType=N \
  --key-schema AttributeName=route_id,KeyType=HASH AttributeName=stop_order,KeyType=RANGE \
  --billing-mode PAY_PER_REQUEST

aws dynamodb create-table --table-name CityBus_BusTracking \
  --attribute-definitions AttributeName=bus_id,AttributeType=S \
  --key-schema AttributeName=bus_id,KeyType=HASH \
  --billing-mode PAY_PER_REQUEST

aws dynamodb create-table --table-name CityBus_AlertSubscriptions \
  --attribute-definitions AttributeName=subscription_id,AttributeType=S \
  --key-schema AttributeName=subscription_id,KeyType=HASH \
  --billing-mode PAY_PER_REQUEST
```

---

## 12. Amazon SNS Configuration

1. Open **Amazon SNS** in the AWS Management Console.
2. Create a **Standard** topic named `CityBusArrivalAlerts`.
3. Copy the Topic ARN (e.g., `arn:aws:sns:ap-south-1:123456789012:CityBusArrivalAlerts`).
4. Set `SNS_TOPIC_ARN` in your server's `.env` file.
5. When a passenger subscribes on `/alerts`, the backend calls `sns.subscribe(Protocol='email', ...)` with a `FilterPolicy` on `bus_number` and `destination_stop`.
6. The passenger clicks **Confirm subscription** in the email sent by AWS SNS.
7. When a bus comes within `ALERT_DISTANCE_THRESHOLD_KM` (default `1.5 km`), the backend publishes an alert to the SNS topic with cooldown throttling (`ALERT_COOLDOWN_MINUTES`, default `15` min) to avoid duplicate spam.

---

## 13. AWS IAM Least-Privilege Permissions

Create an IAM role (e.g., `CityBusEC2Role`) with **EC2** as the trusted entity, attach it as an **EC2 Instance Profile**, and attach the following inline least-privilege policy (replace `<REGION>` and `<ACCOUNT_ID>`):

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "DynamoDBBusTrackingAccess",
      "Effect": "Allow",
      "Action": [
        "dynamodb:GetItem",
        "dynamodb:PutItem",
        "dynamodb:UpdateItem",
        "dynamodb:DeleteItem",
        "dynamodb:Scan",
        "dynamodb:Query"
      ],
      "Resource": [
        "arn:aws:dynamodb:<REGION>:<ACCOUNT_ID>:table/CityBus_Buses",
        "arn:aws:dynamodb:<REGION>:<ACCOUNT_ID>:table/CityBus_BusRoutes",
        "arn:aws:dynamodb:<REGION>:<ACCOUNT_ID>:table/CityBus_BusTracking",
        "arn:aws:dynamodb:<REGION>:<ACCOUNT_ID>:table/CityBus_AlertSubscriptions"
      ]
    },
    {
      "Sid": "SNSArrivalAlertsAccess",
      "Effect": "Allow",
      "Action": [
        "sns:Subscribe",
        "sns:Unsubscribe",
        "sns:Publish"
      ],
      "Resource": "arn:aws:sns:<REGION>:<ACCOUNT_ID>:CityBusArrivalAlerts"
    }
  ]
}
```

**Security Note:** Never hardcode AWS access keys or secret keys in Python, JavaScript, HTML, or `.env`. Boto3 automatically uses the EC2 instance profile credentials.

---

## 14. Amazon EC2 Deployment Instructions

1. **Launch EC2 Instance:** Amazon Linux 2023 or Ubuntu 22.04 LTS (`t2.micro` / `t3.micro` for low-cost testing).
2. **Attach IAM Instance Profile:** Select `CityBusEC2Role` created above.
3. **Configure Security Group Inbound Rules:**
   - SSH (`22`): Your IP only
   - HTTP (`80`): `0.0.0.0/0` (if using Nginx reverse proxy)
   - Custom TCP (`5000`): `0.0.0.0/0` (optional direct access for testing)
4. **Install Python & Dependencies on EC2:**
   ```bash
   sudo apt update && sudo apt install -y python3 python3-venv python3-pip git
   git clone <your-repo-url>
   cd City_Bus_Tracking_System
   python3 -m venv .venv
   source .venv/bin/activate
   pip install -r requirements.txt
   ```
5. **Configure Environment Variables (`.env`):**
   ```bash
   cp .env.example .env
   nano .env
   # Set APP_MODE=aws, AWS_REGION, DynamoDB table names, SNS_TOPIC_ARN, and a strong SECRET_KEY
   ```
6. **Run with Gunicorn (Production WSGI Server):**
   ```bash
   gunicorn --workers 3 --bind 0.0.0.0:5000 app:app
   ```
7. **Run as a systemd Service (auto-restart on reboot):**
   Create `/etc/systemd/system/citybus.service`:
   ```ini
   [Unit]
   Description=CityTrack Bus Tracking Flask App
   After=network.target

   [Service]
   User=ubuntu
   WorkingDirectory=/home/ubuntu/City_Bus_Tracking_System
   ExecStart=/home/ubuntu/City_Bus_Tracking_System/.venv/bin/gunicorn --workers 3 --bind 0.0.0.0:5000 app:app
   Restart=always

   [Install]
   WantedBy=multi-user.target
   ```
   Enable and start:
   ```bash
   sudo systemctl daemon-reload
   sudo systemctl enable --now citybus
   ```

*(Optional)* Place **Nginx** in front of `127.0.0.1:5000` to serve port `80`/`443` with TLS (Let's Encrypt / ACM).

---

## 15. Environment Variables

| Variable | Default | Purpose |
| --- | --- | --- |
| `APP_MODE` | `demo` | `demo` (local JSON) or `aws` (DynamoDB + SNS) |
| `PORT` | `5000` | Port for local Flask server |
| `FLASK_DEBUG` | `false` | Enable/disable Flask debug mode |
| `SECRET_KEY` | dev default | Flask session secret (set strong value in prod) |
| `AVG_BUS_SPEED_KMPH` | `28` | Default average speed for ETA calculation |
| `ALERT_DISTANCE_THRESHOLD_KM` | `1.5` | Distance threshold to trigger arrival alerts |
| `ALERT_COOLDOWN_MINUTES` | `15` | Prevents repeated alert emails for the same stop |
| `AWS_REGION` | `ap-south-1` | AWS region for DynamoDB and SNS |
| `DYNAMODB_BUSES_TABLE` | `CityBus_Buses` | DynamoDB table for buses |
| `DYNAMODB_ROUTES_TABLE` | `CityBus_BusRoutes` | DynamoDB table for ordered bus route stops |
| `DYNAMODB_TRACKING_TABLE` | `CityBus_BusTracking` | DynamoDB table for bus GPS tracking |
| `DYNAMODB_ALERTS_TABLE` | `CityBus_AlertSubscriptions` | DynamoDB table for email alert subscriptions |
| `SNS_TOPIC_ARN` | *(empty)* | Amazon SNS Topic ARN for email alerts |

---

## 16. REST API Endpoints & Testing Instructions

### Main Endpoints

- `GET /health` — Health check
- `GET /api/status` — Mode, storage status, config, and record counts
- `GET /api/buses` — List or search buses (`?bus_number=`, `?source=`, `?destination=`, `?status=`, `?q=`)
- `POST /api/buses` — Create bus
- `GET /api/buses/<bus_id_or_number>` — Bus details, stops, and tracking
- `PUT /api/buses/<bus_id>` — Update bus
- `DELETE /api/buses/<bus_id>` — Delete bus
- `GET /api/routes` & `GET /api/routes/<bus_number>` — Route stops
- `GET /api/stops` — Unique stops or stops for `?bus_number=`
- `GET /api/tracking` & `GET /api/tracking/<bus_id_or_number>` — Tracking & ETA (`?simulate=1&stop=...`)
- `POST /api/tracking/update` — Ingest real GPS coordinates (`bus_number`, `latitude`, `longitude`, optional `speed_kmph`)
- `POST /api/tracking/simulate` — Advance simulated demo GPS (demo mode only)
- `GET /api/eta/<bus_id_or_number>` — Stop-by-stop ETA breakdown
- `GET /api/alerts`, `POST /api/alerts`, `DELETE /api/alerts/<subscription_id>` — Email arrival alerts

### Quick Test (Real GPS Update Simulation)

```powershell
Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:5000/api/tracking/update" `
  -ContentType "application/json" `
  -Body '{"bus_number":"101A","latitude":12.9765,"longitude":77.6380,"speed_kmph":26}'
```

### Verification Checklist

1. Homepage loads with logo, search bar, popular routes, and available buses.
2. Search by bus number (`101A`) and source/destination (`Majestic Bus Station` → `Whitefield ITPL`).
3. Invalid search displays the "No buses found" empty state.
4. Route page renders ordered stops with start/intermediate/destination badges.
5. Tracking page displays the Leaflet OpenStreetMap map, bus marker, route polyline, ETA table, and `DEMO DATA` badges.
6. Alerts page validates email, persists new subscriptions across restarts, logs simulated SNS notifications, and allows removing subscriptions.
