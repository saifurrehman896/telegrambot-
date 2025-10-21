# ...existing code...
from flask import Flask, request, Response, render_template_string, url_for, redirect
from pymongo import MongoClient
from dotenv import load_dotenv
import os
import math
import csv
import io
import time
from telegram import Bot, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.constants import ParseMode
import asyncio
import logging

logger = logging.getLogger(__name__)



load_dotenv()

MONGO_URI = os.getenv("MONGO_URI")
ADMINS = [int(x) for x in os.getenv("ADMINS", "").split(",") if x.strip()]
DASH_TOKEN = os.getenv("ADMIN_DASH_TOKEN", "")  # set a secret token in .env
TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN")

if not MONGO_URI:
    raise RuntimeError("MONGO_URI not set in environment")

client = MongoClient(MONGO_URI)
db = client["broke_bot"]
users_col = db["users"]
claims_col = db["claims"]
tasks_col = db["tasks"]

app = Flask(__name__)

# Initialize Telegram bot
bot = Bot(token=TELEGRAM_TOKEN)


async def broadcast_new_task(tweet_url, reward):
    """Create and broadcast a new task to all users."""
    # Generate auto-incrementing task_id
    last_task = tasks_col.find_one(sort=[("task_id", -1)])
    next_task_id = (last_task["task_id"] + 1) if last_task and "task_id" in last_task else 1

    # Create the new task document
    task_doc = {
        "task_id": next_task_id,
        "url": tweet_url,
        "reward": reward,
        "created_at": time.time(),
        "status": "active"
    }
    tasks_col.insert_one(task_doc)
    
    # Initialize claims record
    claims_col.insert_one({"task_id": next_task_id, "telegram_ids": []})

    # Prepare broadcast message
    message_text = (
        f"📢 <b>New Task #{next_task_id}!</b>\n\n"
        f"💬 Comment <code>$Broke</code> and Retweet this post.\n"
        f"💰 Reward: <b>{reward} Broke Coin</b>\n"
        f"🔗 {tweet_url}"
    )

    keyboard = [
        [
            InlineKeyboardButton("Go to Post", url=tweet_url),
            InlineKeyboardButton("Verify", callback_data=f"verify|{next_task_id}|0")
        ]
    ]
    reply_markup = InlineKeyboardMarkup(keyboard)

    users = list(users_col.find({}))
    sent_count, failed_count = 0, 0

    for user in users:
        try:
            await bot.send_message(
                chat_id=user["telegram_id"],
                text=message_text,
                reply_markup=reply_markup,
                parse_mode=ParseMode.HTML
            )
            sent_count += 1
            logger.info(f"Task #{next_task_id} sent to user {user['telegram_id']}")
        except Exception as e:
            failed_count += 1
            logger.warning(f"Failed to send task to user {user['telegram_id']}: {e}")

    logger.info(f"Task #{next_task_id} broadcast complete: {sent_count} sent, {failed_count} failed")
    return next_task_id, sent_count, failed_count


def check_auth():
    """Simple auth: accept either token or ?admin_id= in query (admin_id must be in ADMINS)."""
    token = request.args.get("token") or request.headers.get("X-Admin-Token")
    if DASH_TOKEN and token == DASH_TOKEN:
        return True
    admin_id = request.args.get("admin_id")
    try:
        if admin_id and int(admin_id) in ADMINS:
            return True
    except Exception:
        pass
    return False


@app.before_request
def require_auth():
    if request.path.startswith("/static"):
        return
    if not check_auth():
        return Response("Unauthorized. Provide ?token=SECRET or ?admin_id=<your_admin_id>", status=401)


BASE_TEMPLATE = """
<!doctype html>
<html lang="en" data-bs-theme="dark">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width,initial-scale=1">
  <title>Broke Bot Dashboard</title>
  <link href="https://cdn.jsdelivr.net/npm/bootstrap@5.3.2/dist/css/bootstrap.min.css" rel="stylesheet">
  <script src="https://cdn.jsdelivr.net/npm/chart.js@4.4.0/dist/chart.umd.min.js"></script>
  <style>
    body {
      background: radial-gradient(circle at top left, #0d1117 0%, #1c1f26 80%);
      color: #e6edf3;
      font-family: 'Inter', 'Segoe UI', sans-serif;
    }
    .navbar {
      background: linear-gradient(90deg, #0d6efd, #6610f2);
      box-shadow: 0 2px 10px rgba(0,0,0,0.4);
    }
    .navbar-brand {
      font-weight: 600;
      letter-spacing: .5px;
    }
    .card {
      background: #161b22;
      border: 1px solid #30363d;
      border-radius: 1rem;
      box-shadow: 0 0 15px rgba(0,0,0,0.3);
      transition: all 0.3s ease;
    }
    .card:hover {
      transform: translateY(-3px);
      border-color: #0d6efd;
      box-shadow: 0 0 20px rgba(13,110,253,0.3);
    }
    .card-hero {
      background: linear-gradient(145deg,#0d6efd33,#6f42c133,#0dcaf033);
      border-radius: 1rem;
      border: 1px solid #2f353d;
    }
    .table {
      color: #f0f6fc;
      border-color: #30363d;
    }
    .table th {
      background: #21262d;
    }
    .mono {
      font-family: 'Roboto Mono', monospace;
    }
    .btn {
      border-radius: 8px;
    }
    footer {
      color: #8b949e;
    }
    .glow {
      text-shadow: 0 0 8px rgba(13,110,253,0.6);
    }
    .chart-card {
      background: radial-gradient(circle at top right, #1c1f26, #111418);
    }
    ::-webkit-scrollbar {
      width: 8px;
    }
    ::-webkit-scrollbar-thumb {
      background: #30363d;
      border-radius: 4px;
    }
  </style>
</head>
<body>
<nav class="navbar navbar-expand-lg navbar-dark mb-4 py-2">
  <div class="container-fluid">
    <a class="navbar-brand glow" href="{{ url_for('index') }}?token={{ token }}">🤖 Broke Bot Dashboard</a>
    <button class="navbar-toggler" type="button" data-bs-toggle="collapse" data-bs-target="#navbarNav">
      <span class="navbar-toggler-icon"></span>
    </button>
    <div class="collapse navbar-collapse" id="navbarNav">
      <ul class="navbar-nav ms-auto">
        <li class="nav-item"><a class="nav-link" href="{{ url_for('index') }}?token={{ token }}">Overview</a></li>
        <li class="nav-item"><a class="nav-link" href="{{ url_for('add_task') }}?token={{ token }}">Add Task</a></li>
        <li class="nav-item"><a class="nav-link" href="{{ url_for('users') }}?token={{ token }}">Users</a></li>
        <li class="nav-item"><a class="nav-link" href="{{ url_for('export_csv') }}?token={{ token }}">Export CSV</a></li>
      </ul>
    </div>
  </div>
</nav>

<div class="container-fluid px-4">

  {% if request.args.get('msg') %}
  <div class="alert alert-success text-center shadow-sm" role="alert">
    {{ request.args.get('msg') }}
  </div>
  {% endif %}

  {% block content %}{% endblock %}
</div>

<footer class="text-center small mt-4 pb-4">© 2025 Broke Bot Admin • {{ now }}</footer>

<script src="https://cdn.jsdelivr.net/npm/bootstrap@5.3.2/dist/js/bootstrap.bundle.min.js"></script>
<script>
document.addEventListener("DOMContentLoaded", () => {
  document.querySelectorAll('.card').forEach(card => {
    card.addEventListener('mouseenter', () => card.style.boxShadow = '0 0 25px rgba(13,110,253,0.4)');
    card.addEventListener('mouseleave', () => card.style.boxShadow = '0 0 15px rgba(0,0,0,0.3)');
  });
});
</script>
</body>
</html>
"""


@app.route("/")
def index():
    token = request.args.get("token", "")
    total_users = users_col.count_documents({})
    total_balance_pipeline = users_col.aggregate([{"$group": {"_id": None, "sum": {"$sum": "$balance"}}}])
    total_balance = next(total_balance_pipeline, {}).get("sum", 0) or 0
    total_balance_fmt = f"{int(total_balance):,}"
    total_tasks = tasks_col.count_documents({})
    total_claims = claims_col.count_documents({})
    
    # Get current minimum withdrawal setting
    config = db.config.find_one({"key": "min_withdraw"})
    current_min_withdraw = config.get("value", 1000) if config else 1000

    top_users = list(users_col.find({}).sort("balance", -1).limit(5))
    for u in top_users:
        u["balance_fmt"] = f"{int(u.get('balance', 0)):,}"

    now_ts = int(time.time())
    day_secs = 86400
    users_by_day = []
    for i in range(6, -1, -1):
        start = now_ts - (i + 1) * day_secs
        end = now_ts - i * day_secs
        count = users_col.count_documents({"registered_at": {"$gt": start, "$lte": end}})
        users_by_day.append(count)
    labels = [time.strftime("%b %d", time.gmtime(now_ts - i * day_secs)) for i in range(6, -1, -1)]

    content = render_template_string(
        BASE_TEMPLATE.replace("{% block content %}{% endblock %}", """
        <div class="row g-3 mb-3">
          <div class="col-12 col-md-6">
            <div class="card card-hero p-3">
              <div class="d-flex justify-content-between align-items-center">
                <div>
                  <h5 class="mb-0">Overview</h5>
                  <div class="small-muted">High level metrics</div>
                </div>
                <div class="text-end">
                  <h3 class="mb-0 mono">{{ total_users }}</h3>
                  <div class="small-muted">Registered users</div>
                </div>
              </div>
              <div class="row mt-3">
                <div class="col">
                  <div class="p-2 bg-white rounded text-dark">
                    <strong>{{ total_tasks }}</strong> tasks
                    <span class="small-muted d-block">Total tasks created</span>
                  </div>
                </div>
                <div class="col">
                  <div class="p-2 bg-white rounded text-dark">
                    <strong>{{ total_claims }}</strong> claims
                    <span class="small-muted d-block">Total task claims</span>
                  </div>
                </div>
                <div class="col">
                  <div class="p-2 bg-white rounded text-dark">
                    <strong>{{ total_balance_fmt }}</strong> Broke
                    <span class="small-muted d-block">Total Spendings</span>
                  </div>
                </div>
              </div>
            </div>
          </div>

          <div class="col-12 col-md-6">
            <div class="card p-3 h-100">
              <h5>Users (top 5 by balance)</h5>
              <div class="list-group list-group-flush">
                {% for u in top_users %}
                  <div class="list-group-item d-flex justify-content-between align-items-center">
                    <div>
                      <div><strong>{{ u.get('x_username') or '—' }}</strong> <span class="small-muted">({{ u.get('telegram_id') }})</span></div>
                      <div class="small-muted">Wallet: {{ u.get('wallet_address','—') }}</div>
                    </div>
                    <div class="text-end">
                      <div class="mono">{{ u['balance_fmt'] }}</div>
                      <a href="{{ url_for('user_detail', telegram_id=u.get('telegram_id')) }}?token={{ token }}" class="btn btn-sm btn-outline-primary mt-1">View</a>
                    </div>
                  </div>
                {% endfor %}
              </div>
            </div>
          </div>
        </div>

        <div class="row g-3">
          <div class="col-12">
            <div class="card p-3">
              <h5>Registrations (last 7 days)</h5>
              <canvas id="registrationsChart" height="80"></canvas>
            </div>
          </div>
        </div>

        <div class="row mt-3">
          <div class="col-12">
            <div class="card p-3">
              <div class="d-flex justify-content-between align-items-center mb-2">
                <h5 class="mb-0">Quick actions</h5>
                <div>
                  <a class="btn btn-sm btn-outline-secondary" href="{{ url_for('users') }}?token={{ token }}">View all users</a>
                  <a class="btn btn-sm btn-outline-success" href="{{ url_for('export_csv') }}?token={{ token }}">Export CSV</a>
                </div>
              </div>
              <div class="small-muted">Use search on the users page to filter by Telegram ID or X username.</div>
            </div>
          </div>
        </div>

        {% if token == DASH_TOKEN %}
        <div class="row mt-4">
          <div class="col-12 col-md-6">
            <div class="card p-4">
              <h5 class="mb-3 text-warning">➕ Add New Task</h5>
              <form method="post" action="{{ url_for('add_task') }}?token={{ token }}">
                <div class="mb-3">
                  <label class="form-label fw-semibold">Task URL</label>
                  <input type="url" name="task_url" class="form-control" required placeholder="https://x.com/somepost/status/...">
                </div>
                <div class="mb-3">
                  <label class="form-label fw-semibold">Reward (Broke Coins)</label>
                  <input type="number" step="0.01" name="reward" class="form-control" required placeholder="5">
                </div>
                <button type="submit" class="btn btn-success">Add Task</button>
              </form>
            </div>
          </div>
          
          <div class="col-12 col-md-6">
            <div class="card p-4">
              <h5 class="mb-3 text-info">⚙️ Bot Configuration</h5>
              <form method="post" action="{{ url_for('set_min_withdraw') }}?token={{ token }}">
                <div class="mb-3">
                  <label class="form-label fw-semibold">Minimum Withdrawal (Broke Coins)</label>
                  <input type="number" name="min_withdraw" class="form-control" required placeholder="1000" value="{{ current_min_withdraw }}">
                  <div class="form-text">Users need this amount to withdraw coins</div>
                </div>
                <button type="submit" class="btn btn-primary">Update Setting</button>
              </form>
            </div>
          </div>
        </div>
        {% endif %}

        <script>
          const labels = {{ labels|tojson }};
          const data = {{ userdata|tojson }};
          const ctx = document.getElementById('registrationsChart').getContext('2d');
          new Chart(ctx, {
            type: 'bar',
            data: {
              labels: labels,
              datasets: [{ label: 'New users', data: data, backgroundColor: '#0d6efd88' }]
            },
            options: { responsive:true, plugins:{legend:{display:false}} }
          });
        </script>
        """),
        total_users=total_users,
        total_tasks=total_tasks,
        total_claims=total_claims,
        total_balance_fmt=total_balance_fmt,
        top_users=top_users,
        token=token,
        current_min_withdraw=current_min_withdraw,
        labels=labels,
        userdata=users_by_day,
        now=time.strftime('%Y-%m-%d %H:%M:%S UTC', time.gmtime()),
        DASH_TOKEN=DASH_TOKEN
    )
    return content

@app.route("/users")
def users():
    token = request.args.get("token", "")
    search = request.args.get("search", "")
    try:
        page = int(request.args.get("page", 1))
    except Exception:
        page = 1
    try:
        per_page = int(request.args.get("per_page", 25))
    except Exception:
        per_page = 25

    query = {}
    if search:
        # search by username or id or wallet (simple)
        if search.isdigit():
            query = {"$or": [{"telegram_id": int(search)}, {"x_username": {"$regex": search, "$options": "i"}}]}
        else:
            query = {"$or": [{"x_username": {"$regex": search, "$options": "i"}}, {"wallet_address": {"$regex": search, "$options": "i"}}]}

    skip = (page - 1) * per_page
    cursor = users_col.find(query).sort("registered_at", -1).skip(skip).limit(per_page)
    users_list = list(cursor)

    for u in users_list:
        u["balance_fmt"] = f"{int(u.get('balance', 0)):,}"

    tasks_count = {u["telegram_id"]: claims_col.count_documents({"telegram_ids": u["telegram_id"]}) for u in users_list}
    regs = {u["telegram_id"]: (time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(u.get("registered_at", 0))) if u.get("registered_at") else "—") for u in users_list}

    total_users = users_col.count_documents(query)
    pages = max(1, (total_users + per_page - 1) // per_page)

    content = render_template_string(
        BASE_TEMPLATE.replace("{% block content %}{% endblock %}", """
        <h2 class="mb-4">Users List</h2>
        <form method="get" action="/users" class="mb-3 row g-2">
            <input type="hidden" name="token" value="{{ token }}">
            <div class="col-md-6">
              <input type="text" name="search" value="{{ search }}" placeholder="Search telegram id, username or wallet" class="form-control">
            </div>
            <div class="col-auto">
              <select name="per_page" class="form-select">
                <option value="10" {% if per_page==10 %}selected{% endif %}>10</option>
                <option value="25" {% if per_page==25 %}selected{% endif %}>25</option>
                <option value="50" {% if per_page==50 %}selected{% endif %}>50</option>
                <option value="100" {% if per_page==100 %}selected{% endif %}>100</option>
              </select>
            </div>
            <div class="col-auto">
              <button type="submit" class="btn btn-primary">Search</button>
            </div>
        </form>

        <div class="table-responsive">
        <table class="table table-bordered table-striped">
            <tr>
                <th>ID</th><th>Username</th><th>Balance</th>
                <th>Wallet</th><th>Tasks Done</th><th>Registered</th><th>Actions</th>
            </tr>
            {% for u in users %}
            <tr>
                <td class="mono">{{ u.telegram_id }}</td>
                <td>{{ u.x_username or '—' }}</td>
                <td>{{ u.balance_fmt }}</td>
                <td>{{ u.wallet_address or '—' }}</td>
                <td>{{ tasks_count[u.telegram_id] }}</td>
                <td>{{ regs[u.telegram_id] }}</td>
                <td><a href="{{ url_for('user_detail', telegram_id=u.telegram_id) }}?token={{ token }}" class="btn btn-sm btn-info">View</a></td>
            </tr>
            {% endfor %}
        </table>
        </div>

        <nav aria-label="pager">
          <ul class="pagination">
            {% if page>1 %}
              <li class="page-item"><a class="page-link" href="{{ base }}&page={{ page-1 }}">Previous</a></li>
            {% endif %}
            <li class="page-item active"><span class="page-link">{{ page }}</span></li>
            {% if page<pages %}
              <li class="page-item"><a class="page-link" href="{{ base }}&page={{ page+1 }}">Next</a></li>
            {% endif %}
          </ul>
        </nav>

        <p>Page {{ page }} of {{ pages }}</p>
        """),
        users=users_list,
        token=token,
        search=search,
        per_page=per_page,
        page=page,
        pages=pages,
        base=f"/users?token={token}&per_page={per_page}&search={search}",
        tasks_count=tasks_count,
        regs=regs,
        now=time.strftime('%Y-%m-%d %H:%M:%S UTC', time.gmtime())
    )
    return content


@app.route("/user/<int:telegram_id>")
def user_detail(telegram_id):
    token = request.args.get("token", "")
    user = users_col.find_one({"telegram_id": telegram_id})
    if not user:
        return Response("User not found", status=404)

    tasks_done_cursor = claims_col.find({"telegram_ids": telegram_id})
    tasks_list = [c.get("task_id") for c in tasks_done_cursor]
    payouts = user.get("payouts", [])
    referrals_count = user.get("referrals_count", 0)
    referred_by = user.get("referred_by", "—")

    user_balance_fmt = f"{int(user.get('balance', 0)):,}"

    content = render_template_string(
        BASE_TEMPLATE.replace("{% block content %}{% endblock %}", """
        <h2>User Details</h2>
        <table class="table">
            <tr><th>ID</th><td>{{ user.telegram_id }}</td></tr>
            <tr><th>Username</th><td>{{ user.x_username or '—' }}</td></tr>
            <tr><th>Balance</th><td>{{ user.balance_fmt }}</td></tr>
            <tr><th>Wallet</th><td>{{ user.wallet_address or '—' }}</td></tr>
            <tr><th>Referral Code</th><td>{{ user.referral_code or '—' }}</td></tr>
            <tr><th>Referrals</th><td>{{ referrals_count }}</td></tr>
            <tr><th>Referred By</th><td>{{ referred_by }}</td></tr>
            <tr><th>Registered</th><td>{{ reg_str }}</td></tr>
            <tr><th>Tasks Done</th><td>{{ tasks_done_count }}</td></tr>
        </table>

        <h4>Payouts</h4>
        <table class="table">
            <tr><th>Requested At</th><th>Amount</th><th>Wallet</th><th>Status</th><th>Tx</th></tr>
            {% for p in payouts %}
            <tr>
                <td>{{ p.requested_at_str }}</td>
                <td>{{ p.amount }}</td>
                <td>{{ p.wallet }}</td>
                <td>{{ p.status }}</td>
                <td>{{ p.tx_signature or '—' }}</td>
            </tr>
            {% endfor %}
        </table>
        """),
        user=type("U", (object,), {
            "telegram_id": user.get("telegram_id"),
            "x_username": user.get("x_username"),
            "balance": user.get("balance", 0),
            "balance_fmt": user_balance_fmt,
            "wallet_address": user.get("wallet_address"),
            "referral_code": user.get("referral_code"),
        }),
        payouts=[{
            "requested_at_str": time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(p.get("requested_at", p.get("timestamp", 0)))),
            "amount": p.get("amount", 0),
            "wallet": p.get("wallet", "—"),
            "status": p.get("status", "—"),
            "tx_signature": p.get("tx_signature", p.get("tx")),
        } for p in payouts],
        referrals_count=referrals_count,
        referred_by=referred_by,
        reg_str=time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(user.get("registered_at", 0))) if user.get("registered_at") else "—",
        tasks_done_count=claims_col.count_documents({"telegram_ids": telegram_id}),
        token=token,
        now=time.strftime('%Y-%m-%d %H:%M:%S UTC', time.gmtime())
    )
    return content


@app.route("/export")
def export_csv():
    token = request.args.get("token", "")
    cursor = users_col.find({})
    si = io.StringIO()
    cw = csv.writer(si)
    headers = ["telegram_id", "x_username", "balance", "wallet_address", "registered_at", "referral_code", "referred_by", "referrals_count"]
    cw.writerow(headers)
    for u in cursor:
        cw.writerow([
            u.get("telegram_id"),
            u.get("x_username", ""),
            int(u.get("balance", 0)),
            u.get("wallet_address", ""),
            time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(u.get("registered_at", 0))) if u.get("registered_at") else "",
            u.get("referral_code", ""),
            u.get("referred_by", ""),
            u.get("referrals_count", 0)
        ])
    output = si.getvalue()
    return Response(output, mimetype="text/csv", headers={"Content-Disposition":"attachment;filename=users_export.csv"})


@app.route("/set_min_withdraw", methods=["POST"])
def set_min_withdraw():
    token = request.args.get("token", "")
    if token != DASH_TOKEN:
        return Response("Unauthorized", status=401)
    
    try:
        min_withdraw = int(request.form.get("min_withdraw"))
        if min_withdraw < 1:
            return render_template_string(
                BASE_TEMPLATE.replace("{% block content %}{% endblock %}", """
                <div class='alert alert-danger mt-4'>Minimum withdrawal must be at least 1</div>
                <a href='/?token={{ token }}' class='btn btn-primary mt-3'>⬅️ Back to Dashboard</a>
                """),
                token=token
            )
        
        # Update or insert the configuration
        db.config.update_one(
            {"key": "min_withdraw"},
            {"$set": {"key": "min_withdraw", "value": min_withdraw, "updated_at": time.time()}},
            upsert=True
        )
        
        msg = f"✅ Minimum withdrawal updated to {min_withdraw:,} Broke Coins"
        return render_template_string(
            BASE_TEMPLATE.replace("{% block content %}{% endblock %}", f"""
            <div class='alert alert-success mt-4'>{msg}</div>
            <a href='/?token={token}' class='btn btn-primary mt-3'>⬅️ Back to Dashboard</a>
            """),
            token=token
        )
    except Exception as e:
        return render_template_string(
            BASE_TEMPLATE.replace("{% block content %}{% endblock %}", f"""
            <div class='alert alert-danger mt-4'>Error: {str(e)}</div>
            <a href='/?token={token}' class='btn btn-primary mt-3'>⬅️ Back to Dashboard</a>
            """),
            token=token
        )


@app.route("/add_task", methods=["GET", "POST"])
def add_task():
    token = request.args.get("token", "")
    if token != DASH_TOKEN:
        return Response("Unauthorized", status=403)

    if request.method == "POST":
        tweet_url = request.form.get("task_url", "").strip()
        reward = float(request.form.get("reward", 0))

        if not tweet_url or reward <= 0:
            return Response("Invalid task data", status=400)

        # Run async broadcast
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        task_id, sent_count, failed_count = loop.run_until_complete(
            broadcast_new_task(tweet_url, reward)
        )
        loop.close()

        msg = f"✅ Task #{task_id} added and sent to {sent_count} users ({failed_count} failed)."
        return render_template_string(
            BASE_TEMPLATE.replace("{% block content %}{% endblock %}", f"""
            <div class='alert alert-success mt-4'>{msg}</div>
            <a href='/?token={token}' class='btn btn-primary mt-3'>⬅️ Back to Dashboard</a>
            """),
            token=token,
            now=time.strftime('%Y-%m-%d %H:%M:%S UTC', time.gmtime())
        )

    # GET → show the Add Task form
    return render_template_string(
        BASE_TEMPLATE.replace("{% block content %}{% endblock %}", """
        <h2 class="mb-4 text-warning">➕ Add New Task</h2>
        <form method="post" class="card p-4" style="max-width:600px;">
            <div class="mb-3">
                <label class="form-label">Task URL</label>
                <input type="url" name="task_url" class="form-control" required placeholder="https://x.com/yourpost/status/...">
            </div>
            <div class="mb-3">
                <label class="form-label">Reward (Broke Coins)</label>
                <input type="number" step="0.01" name="reward" class="form-control" required placeholder="5">
            </div>
            <button type="submit" class="btn btn-success">Add Task</button>
            <a href="{{ url_for('index') }}?token={{ token }}" class="btn btn-secondary ms-2">Cancel</a>
        </form>
        """),
        token=token,
        now=time.strftime('%Y-%m-%d %H:%M:%S UTC', time.gmtime())
    )


if __name__ == "__main__":
    port = int(os.getenv("DASH_PORT", "8000"))
    app.run(host="0.0.0.0", port=port, debug=False)
