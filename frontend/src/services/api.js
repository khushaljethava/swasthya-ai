import axios from 'axios'

// Main API instance for backend (port 8000)
const api = axios.create({
  baseURL: '/api',
  headers: {
    'Content-Type': 'application/json'
  }
})

// Webhook API instance for webhook service (port 3001)
const webhookApi = axios.create({
  baseURL: 'http://localhost:3001',
  headers: {
    'Content-Type': 'application/json'
  }
})

// Add token to requests if available
api.interceptors.request.use(
  (config) => {
    const token = localStorage.getItem('token')
    if (token) {
      config.headers.Authorization = `Bearer ${token}`
    }
    return config
  },
  (error) => {
    return Promise.reject(error)
  }
)

// Handle 401 errors (unauthorized)
api.interceptors.response.use(
  (response) => response,
  (error) => {
    if (error.response?.status === 401) {
      localStorage.removeItem('token')
      localStorage.removeItem('user')
      window.location.href = '/login'
    }
    return Promise.reject(error)
  }
)

// API service functions
export const apiService = {
  // Admin endpoints
  login: (email, password) => api.post('/admin/login', { email, password }),
  getAnalytics: () => api.get('/admin/analytics'),
  getReports: (params = {}) => api.get('/admin/reports', { params }),
  syncReports: () => api.post('/admin/reports/sync'),
  getReportContent: (phoneNumber, reportId = null) => {
    const params = reportId ? { report_id: reportId } : {}
    return api.get(`/admin/report/${phoneNumber}`, { params })
  },
  getAnalysisResults: () => api.get('/admin/analysis-results'),
  getAnalysisResult: (phoneNumber, callId) => api.get(`/admin/analysis-result/${phoneNumber}`, { params: { call_id: callId } }),
  updateAnalysisResult: (resultId, analysisData) => api.put(`/admin/analysis-result/${resultId}`, { analysis_data: analysisData }),
  
  // Report endpoints
  exportReport: (mobileNumber) => api.post('/export_report', { mobile_number: mobileNumber }),
  analyzeTranscript: (mobileNumber) => api.post('/analyze_transcript', { mobile_number: mobileNumber }),
  
  // Webhook endpoints
  getWebhookData: (phoneNumber) => webhookApi.get(`/webhook/data/${phoneNumber}`),
  listWebhookData: () => webhookApi.get('/webhook/data'),
  
  // PDF upload
  uploadPDF: (formData) => api.post('/upload_pdf', formData, {
    headers: { 'Content-Type': 'multipart/form-data' }
  }),
  
  // Vobiz endpoints
  makeOutboundCall: (data) => api.post('/vobiz/outbound', data),
  setupVobiz: () => api.post('/vobiz/setup'),
  configInboundAgent: (config) => api.post('/vobiz/config/inbound', config),
  
  // Voice endpoints
  getCalls: () => api.get('/voice/calls'),
  uploadPDFRAG: (formData) => api.post('/voice/rag/upload-pdf', formData, {
    headers: { 'Content-Type': 'multipart/form-data' }
  }),
  addTextRAG: (data) => api.post('/voice/rag/add-text', data),
  searchRAG: (query) => api.get('/voice/rag/search', { params: { query } })
}

export default api
export { webhookApi }

