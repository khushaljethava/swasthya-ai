import React, { useState, useEffect } from 'react'
import { useNavigate } from 'react-router-dom'
import { useAuth } from '../context/AuthContext'
import { apiService } from '../services/api'
import './Reports.css'

const Reports = () => {
  const { user, logout } = useAuth()
  const navigate = useNavigate()
  const [reports, setReports] = useState([])
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const [searchPhone, setSearchPhone] = useState('')
  const [selectedReport, setSelectedReport] = useState(null)
  const [reportData, setReportData] = useState(null)
  const [pagination, setPagination] = useState({ limit: 50, offset: 0, total: 0, has_more: false })

  useEffect(() => {
    fetchReports(true) // Auto-sync on initial load
  }, [])

  const fetchReports = async (autoSync = false, offset = 0) => {
    try {
      setLoading(true)
      const params = {
        limit: pagination.limit || 50,
        offset: offset
      }
      if (searchPhone.trim()) {
        params.phone_number = searchPhone.trim()
      }
      const response = await apiService.getReports(params)
      const reportsList = response.data.reports || []
      setReports(reportsList)
      setPagination({
        limit: response.data.limit || 50,
        offset: response.data.offset || 0,
        total: response.data.total || 0,
        has_more: response.data.has_more || false
      })
      setError('')
      
      // If no reports found and autoSync is enabled, try to sync from filesystem
      if (reportsList.length === 0 && autoSync) {
        try {
          const syncResponse = await apiService.syncReports()
          if (syncResponse.data.synced > 0 || syncResponse.data.updated > 0) {
            // Fetch reports again after sync
            const refreshResponse = await apiService.getReports(params)
            setReports(refreshResponse.data.reports || [])
            setPagination({
              limit: refreshResponse.data.limit || 50,
              offset: refreshResponse.data.offset || 0,
              total: refreshResponse.data.total || 0,
              has_more: refreshResponse.data.has_more || false
            })
          }
        } catch (syncErr) {
          console.log('Sync failed or no files to sync:', syncErr)
        }
      }
    } catch (err) {
      setError('Failed to load reports')
      console.error(err)
    } finally {
      setLoading(false)
    }
  }

  const handleSearch = async () => {
    if (!searchPhone.trim()) {
      fetchReports()
      return
    }

    try {
      setLoading(true)
      setError('')
      
      // First, try to get webhook data
      let webhookData = null
      try {
        const webhookResponse = await apiService.getWebhookData(searchPhone.trim())
        webhookData = webhookResponse.data
      } catch (webhookErr) {
        console.log('No webhook data found, will try to analyze transcript')
      }
      
      // Try to export/generate report
      try {
        const response = await apiService.exportReport(searchPhone.trim())
        if (response.data.success) {
          fetchReports()
          setSearchPhone('')
        }
      } catch (exportErr) {
        // If export fails, try to analyze transcript first
        try {
          await apiService.analyzeTranscript(searchPhone.trim())
          // After analysis, try export again
          const exportResponse = await apiService.exportReport(searchPhone.trim())
          if (exportResponse.data.success) {
            fetchReports()
            setSearchPhone('')
          }
        } catch (analyzeErr) {
          setError(analyzeErr.response?.data?.detail || 'Failed to generate report. Make sure transcript data exists.')
        }
      }
    } catch (err) {
      setError(err.response?.data?.detail || 'Failed to fetch report')
    } finally {
      setLoading(false)
    }
  }

  const handleViewReport = async (phoneNumber, reportId = null) => {
    try {
      setLoading(true)
      setError('')
      
      // First try to export the report if it doesn't exist
      try {
        await apiService.exportReport(phoneNumber)
      } catch (exportErr) {
        // If export fails, try to analyze and then export
        try {
          await apiService.analyzeTranscript(phoneNumber)
          await apiService.exportReport(phoneNumber)
        } catch (analyzeErr) {
          console.log('Analysis/export failed, trying to fetch existing report')
        }
      }
      
      // Fetch the report content from database (fast)
      const reportResponse = await apiService.getReportContent(phoneNumber, reportId)
      const data = reportResponse.data.data || reportResponse.data.content // Support both new JSON format and legacy
      
      // If it's a string (legacy markdown), try to parse as JSON or keep as string
      let jsonData = data
      if (typeof data === 'string') {
        try {
          jsonData = JSON.parse(data)
        } catch (e) {
          // If parsing fails, it might be legacy markdown
          jsonData = { raw_content: data, format: 'legacy_markdown' }
        }
      }
      
      setReportData(jsonData)
      setSelectedReport({
        phoneNumber,
        filename: reportResponse.data.filename,
        createdAt: reportResponse.data.created_at
      })
    } catch (err) {
      setError(err.response?.data?.detail || 'Failed to view report')
    } finally {
      setLoading(false)
    }
  }
  
  const closeReportModal = () => {
    setSelectedReport(null)
    setReportData(null)
  }
  
  // JSON Viewer Component
  const JsonViewer = ({ data, level = 0 }) => {
    if (data === null) {
      return <span className="json-null">null</span>
    }
    
    if (data === undefined) {
      return <span className="json-undefined">undefined</span>
    }
    
    if (typeof data === 'string') {
      return <span className="json-string">"{data}"</span>
    }
    
    if (typeof data === 'number') {
      return <span className="json-number">{data}</span>
    }
    
    if (typeof data === 'boolean') {
      return <span className="json-boolean">{data.toString()}</span>
    }
    
    if (Array.isArray(data)) {
      if (data.length === 0) {
        return <span className="json-array-empty">[]</span>
      }
      return (
        <div className="json-array">
          <span className="json-bracket">[</span>
          <div className="json-indent">
            {data.map((item, index) => (
              <div key={index} className="json-item">
                <JsonViewer data={item} level={level + 1} />
                {index < data.length - 1 && <span className="json-comma">,</span>}
              </div>
            ))}
          </div>
          <span className="json-bracket">]</span>
        </div>
      )
    }
    
    if (typeof data === 'object') {
      const keys = Object.keys(data)
      if (keys.length === 0) {
        return <span className="json-object-empty">{'{}'}</span>
      }
      return (
        <div className="json-object">
          <span className="json-bracket">{'{'}</span>
          <div className="json-indent">
            {keys.map((key, index) => (
              <div key={key} className="json-item">
                <span className="json-key">"{key}"</span>
                <span className="json-colon">:</span>
                <JsonViewer data={data[key]} level={level + 1} />
                {index < keys.length - 1 && <span className="json-comma">,</span>}
              </div>
            ))}
          </div>
          <span className="json-bracket">{'}'}</span>
        </div>
      )
    }
    
    return <span>{String(data)}</span>
  }
  
  const handleViewWebhookData = async (phoneNumber) => {
    try {
      setLoading(true)
      setError('')
      const response = await apiService.getWebhookData(phoneNumber)
      const data = response.data
      
      // Open webhook data in new window
      const newWindow = window.open('', '_blank')
      newWindow.document.write(`
        <html>
          <head>
            <title>Webhook Data - ${phoneNumber}</title>
            <style>
              body { font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Oxygen, Ubuntu, Cantarell, sans-serif; padding: 2rem; max-width: 1400px; margin: 0 auto; background: #f5f5f5; }
              pre { white-space: pre-wrap; word-wrap: break-word; background: white; padding: 1.5rem; border-radius: 8px; box-shadow: 0 2px 4px rgba(0,0,0,0.1); overflow-x: auto; }
              h1 { color: #667eea; margin-bottom: 1rem; }
              .info { background: #e3f2fd; padding: 1rem; border-radius: 8px; margin-bottom: 1rem; }
            </style>
          </head>
          <body>
            <h1>Webhook Data - ${phoneNumber}</h1>
            <div class="info">
              <strong>Status:</strong> ${data.status}<br/>
              <strong>Retrieved At:</strong> ${new Date(data.retrieved_at).toLocaleString()}
            </div>
            <pre>${JSON.stringify(data.data, null, 2)}</pre>
          </body>
        </html>
      `)
    } catch (err) {
      setError(err.response?.data?.detail || 'Failed to view webhook data')
    } finally {
      setLoading(false)
    }
  }

  const handleLogout = () => {
    logout()
    navigate('/login')
  }

  return (
    <div className="reports-container">
      <header className="reports-header">
        <h1>Patient Reports</h1>
        <div className="header-actions">
          <span className="user-name">Welcome, {user?.email}</span>
          <button onClick={() => navigate('/dashboard')} className="nav-button">
            Dashboard
          </button>
          <button onClick={handleLogout} className="logout-button">
            Logout
          </button>
        </div>
      </header>

      <main className="reports-content">
        <div className="search-section">
          <div className="search-box">
            <input
              type="text"
              placeholder="Enter phone number to search..."
              value={searchPhone}
              onChange={(e) => setSearchPhone(e.target.value)}
              onKeyPress={(e) => e.key === 'Enter' && handleSearch()}
            />
            <button onClick={handleSearch} disabled={loading}>
              {loading ? 'Searching...' : 'Search'}
            </button>
          </div>
          <button onClick={() => fetchReports(false, 0)} className="refresh-button">
            Refresh
          </button>
          <button 
            onClick={async () => {
              try {
                setLoading(true)
                const syncResponse = await apiService.syncReports()
                if (syncResponse.data.synced > 0 || syncResponse.data.updated > 0) {
                  await fetchReports(false, pagination.offset)
                  setError('')
                } else {
                  setError(syncResponse.data.message || 'No new reports to sync')
                }
              } catch (err) {
                setError(err.response?.data?.detail || 'Failed to sync reports')
              } finally {
                setLoading(false)
              }
            }} 
            className="sync-button"
            disabled={loading}
          >
            Sync Reports
          </button>
        </div>

        {error && <div className="error-message">{error}</div>}

        {loading && !reports.length ? (
          <div className="loading">Loading reports...</div>
        ) : (
          <div className="reports-list">
            {reports.length === 0 ? (
              <div className="no-reports">No reports found</div>
            ) : (
              <table className="reports-table">
                <thead>
                  <tr>
                    <th>Phone Number</th>
                    <th>Filename</th>
                    <th>Generated At</th>
                    <th>Actions</th>
                  </tr>
                </thead>
                <tbody>
                  {reports.map((report, index) => (
                    <tr key={index}>
                      <td>{report.phone_number}</td>
                      <td>{report.filename}</td>
                      <td>
                        {report.created_at
                          ? new Date(report.created_at).toLocaleString()
                          : 'N/A'}
                      </td>
                      <td>
                        <div className="action-buttons">
                          <button
                            onClick={() => handleViewReport(report.phone_number, report.id)}
                            className="view-button"
                            title="View Report"
                          >
                            View Report
                          </button>
                          <button
                            onClick={() => handleViewWebhookData(report.phone_number)}
                            className="webhook-button"
                            title="View Webhook Data"
                          >
                            Webhook Data
                          </button>
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
            {pagination.total > 0 && (
              <div className="pagination-controls">
                <div className="pagination-info">
                  Showing {pagination.offset + 1} - {Math.min(pagination.offset + pagination.limit, pagination.total)} of {pagination.total}
                </div>
                <div className="pagination-buttons">
                  <button
                    onClick={() => fetchReports(false, Math.max(0, pagination.offset - pagination.limit))}
                    disabled={pagination.offset === 0 || loading}
                    className="pagination-button"
                  >
                    Previous
                  </button>
                  <button
                    onClick={() => fetchReports(false, pagination.offset + pagination.limit)}
                    disabled={!pagination.has_more || loading}
                    className="pagination-button"
                  >
                    Next
                  </button>
                </div>
              </div>
            )}
          </div>
        )}
      </main>

      {/* JSON Report Modal */}
      {selectedReport && reportData && (
        <div className="report-modal-overlay" onClick={closeReportModal}>
          <div className="report-modal-content" onClick={(e) => e.stopPropagation()}>
            <div className="report-modal-header">
              <h2>Clinical Report - {selectedReport.phoneNumber}</h2>
              <div className="header-actions-modal">
                <button 
                  className="copy-json-button"
                  onClick={() => {
                    navigator.clipboard.writeText(JSON.stringify(reportData, null, 2))
                    alert('JSON copied to clipboard!')
                  }}
                >
                  Copy JSON
                </button>
                <button className="close-button" onClick={closeReportModal}>×</button>
              </div>
            </div>
            <div className="report-modal-body">
              <div className="json-viewer-container">
                <JsonViewer data={reportData} />
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}

export default Reports

