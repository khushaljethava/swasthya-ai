import React, { useState, useEffect } from 'react'
import { useNavigate } from 'react-router-dom'
import { useAuth } from '../context/AuthContext'
import { apiService } from '../services/api'
import {
  BarChart,
  Bar,
  XAxis,
  YAxis,
  CartesianGrid,
  Tooltip,
  Legend,
  ResponsiveContainer,
  PieChart,
  Pie,
  Cell
} from 'recharts'
import './Dashboard.css'

const Dashboard = () => {
  const { user, logout } = useAuth()
  const navigate = useNavigate()
  const [analytics, setAnalytics] = useState(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')

  useEffect(() => {
    fetchAnalytics()
  }, [])

  const fetchAnalytics = async () => {
    try {
      setLoading(true)
      const response = await apiService.getAnalytics()
      setAnalytics(response.data)
      setError('')
    } catch (err) {
      setError('Failed to load analytics data')
      console.error(err)
    } finally {
      setLoading(false)
    }
  }

  const handleLogout = () => {
    logout()
    navigate('/login')
  }

  const COLORS = ['#667eea', '#764ba2', '#f093fb', '#4facfe', '#00f2fe']

  if (loading) {
    return (
      <div className="dashboard-container">
        <div className="loading">Loading analytics...</div>
      </div>
    )
  }

  if (error) {
    return (
      <div className="dashboard-container">
        <div className="error">{error}</div>
      </div>
    )
  }

  return (
    <div className="dashboard-container">
      <header className="dashboard-header">
        <h1>SwasthyaAI Admin Dashboard</h1>
        <div className="header-actions">
          <span className="user-name">Welcome, {user?.email}</span>
          <button onClick={() => navigate('/reports')} className="nav-button">
            Reports
          </button>
          <button onClick={() => navigate('/analysis')} className="nav-button">
            Analysis
          </button>
          <button onClick={handleLogout} className="logout-button">
            Logout
          </button>
        </div>
      </header>

      <main className="dashboard-content">
        <div className="stats-grid">
          <div className="stat-card">
            <h3>Total Calls</h3>
            <p className="stat-value">{analytics?.total_calls || 0}</p>
          </div>
          <div className="stat-card">
            <h3>Active Calls</h3>
            <p className="stat-value">{analytics?.active_calls || 0}</p>
          </div>
          <div className="stat-card">
            <h3>Total Patients</h3>
            <p className="stat-value">{analytics?.total_patients || 0}</p>
          </div>
          <div className="stat-card">
            <h3>Reports Generated</h3>
            <p className="stat-value">{analytics?.total_reports || 0}</p>
          </div>
        </div>

        <div className="charts-grid">
          <div className="chart-card">
            <h2>Calls by Status</h2>
            <ResponsiveContainer width="100%" height={300}>
              <PieChart>
                <Pie
                  data={analytics?.calls_by_status || []}
                  cx="50%"
                  cy="50%"
                  labelLine={false}
                  label={({ name, percent }) => `${name} ${(percent * 100).toFixed(0)}%`}
                  outerRadius={80}
                  fill="#8884d8"
                  dataKey="value"
                >
                  {(analytics?.calls_by_status || []).map((entry, index) => (
                    <Cell key={`cell-${index}`} fill={COLORS[index % COLORS.length]} />
                  ))}
                </Pie>
                <Tooltip />
              </PieChart>
            </ResponsiveContainer>
          </div>

          <div className="chart-card">
            <h2>Calls by Direction</h2>
            <ResponsiveContainer width="100%" height={300}>
              <BarChart data={analytics?.calls_by_direction || []}>
                <CartesianGrid strokeDasharray="3 3" />
                <XAxis dataKey="name" />
                <YAxis />
                <Tooltip />
                <Legend />
                <Bar dataKey="value" fill="#667eea" />
              </BarChart>
            </ResponsiveContainer>
          </div>
        </div>

        <div className="recent-activity">
          <h2>Recent Calls</h2>
          <div className="activity-table">
            <table>
              <thead>
                <tr>
                  <th>Phone Number</th>
                  <th>Direction</th>
                  <th>Status</th>
                  <th>Timestamp</th>
                </tr>
              </thead>
              <tbody>
                {(analytics?.recent_calls || []).map((call, index) => (
                  <tr key={index}>
                    <td>{call.phone_number}</td>
                    <td>{call.direction}</td>
                    <td>
                      <span className={`status-badge status-${call.status}`}>
                        {call.status}
                      </span>
                    </td>
                    <td>{new Date(call.timestamp).toLocaleString()}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      </main>
    </div>
  )
}

export default Dashboard

