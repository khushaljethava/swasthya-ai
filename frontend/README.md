# SwasthyaAI Admin Dashboard - React Frontend

A modern React.js admin dashboard for managing SwasthyaAI patient reports and analytics.

## Features

- 🔐 **Admin Authentication** - Secure login with JWT tokens
- 📊 **Analytics Dashboard** - Real-time analytics with charts and statistics
- 📋 **Patient Reports** - View and manage patient clinical reports
- 🔍 **Webhook Data Integration** - View call transcript data from webhook service
- 🎨 **Modern UI** - Beautiful, responsive design with gradient themes

## Prerequisites

- Node.js 16+ and npm/yarn
- PostgreSQL database (configured in backend)
- Python backend running on `http://localhost:8000`
- Webhook service running on `http://localhost:3001` (optional)

## Installation

1. Navigate to the frontend directory:
```bash
cd frontend
```

2. Install dependencies:
```bash
npm install
```

## Configuration

The frontend is configured to connect to:
- **Backend API**: `http://localhost:8000` (proxied through `/api`)
- **Webhook Service**: `http://localhost:3001` (direct connection)

To change these URLs, edit:
- `frontend/vite.config.js` - For backend proxy
- `frontend/src/services/api.js` - For webhook API base URL

## Running the Development Server

```bash
npm run dev
```

The app will be available at `http://localhost:3000`

## Building for Production

```bash
npm run build
```

The production build will be in the `dist` directory.

## Project Structure

```
frontend/
├── src/
│   ├── pages/
│   │   ├── Login.jsx          # Admin login page
│   │   ├── Dashboard.jsx      # Analytics dashboard
│   │   └── Reports.jsx         # Patient reports listing
│   ├── context/
│   │   └── AuthContext.jsx    # Authentication context
│   ├── services/
│   │   └── api.js              # API service layer
│   ├── App.jsx                 # Main app component with routing
│   └── main.jsx                # Entry point
├── index.html
├── vite.config.js              # Vite configuration
└── package.json
```

## API Endpoints Used

### Admin Endpoints
- `POST /admin/login` - Admin authentication
- `GET /admin/analytics` - Dashboard analytics
- `GET /admin/reports` - List all reports
- `GET /admin/report/{phone_number}` - Get report content

### Report Endpoints
- `POST /export_report` - Export/generate report for a phone number
- `POST /analyze_transcript` - Analyze patient transcript

### Webhook Endpoints
- `GET http://localhost:3001/webhook/data/{phone_number}` - Get webhook data

## Usage

### Login
1. Navigate to `http://localhost:3000/login`
2. Enter admin credentials (configured in PostgreSQL database)
3. Default admin can be created using the database initialization script

### Dashboard
- View analytics including:
  - Total calls
  - Active calls
  - Total patients
  - Reports generated
  - Calls by status (pie chart)
  - Calls by direction (bar chart)
  - Recent calls table

### Reports
- View all patient reports
- Search for reports by phone number
- View report content (opens in new window)
- View webhook data (call transcript and metadata)

## Database Setup

Make sure the PostgreSQL database is initialized with:
- `admin_users` table for authentication
- `call_records` table for call data
- `reports` table for report tracking

Run the database initialization script from the backend:
```bash
python database/init_db.py
```

## Troubleshooting

### CORS Issues
If you encounter CORS errors when accessing the webhook API:
- Make sure the webhook service (port 3001) allows CORS from `http://localhost:3000`
- Or update the webhook API base URL in `api.js` to use a proxy

### Authentication Issues
- Make sure the backend is running on port 8000
- Check that JWT_SECRET is configured in the backend
- Verify admin user exists in the database

### API Connection Issues
- Verify backend is running: `http://localhost:8000`
- Check browser console for API errors
- Verify proxy configuration in `vite.config.js`

## Technologies Used

- **React 18** - UI framework
- **React Router** - Routing
- **Axios** - HTTP client
- **Recharts** - Chart library
- **Vite** - Build tool
- **CSS3** - Styling

## License

Part of the SwasthyaAI project.

