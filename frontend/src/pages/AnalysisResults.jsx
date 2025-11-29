import React, { useState, useEffect } from 'react'
import { useNavigate, useParams } from 'react-router-dom'
import { useAuth } from '../context/AuthContext'
import { apiService } from '../services/api'
import './AnalysisResults.css'

const AnalysisResults = () => {
  const { user, logout } = useAuth()
  const navigate = useNavigate()
  const { phoneNumber } = useParams()
  const [results, setResults] = useState([])
  const [selectedResult, setSelectedResult] = useState(null)
  const [editingData, setEditingData] = useState(null)
  const [loading, setLoading] = useState(false)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')
  const [success, setSuccess] = useState('')

  useEffect(() => {
    fetchResults()
  }, [])

  useEffect(() => {
    if (phoneNumber) {
      fetchResultForPhone(phoneNumber)
    }
  }, [phoneNumber])

  const fetchResults = async () => {
    try {
      setLoading(true)
      const response = await apiService.getAnalysisResults()
      setResults(response.data.results || [])
      setError('')
    } catch (err) {
      setError('Failed to load analysis results')
      console.error(err)
    } finally {
      setLoading(false)
    }
  }

  const fetchResultForPhone = async (phoneNumber) => {
    try {
      setLoading(true)
      const response = await apiService.getAnalysisResult(phoneNumber)
      if (response.data) {
        setSelectedResult(response.data)
        setEditingData(JSON.parse(JSON.stringify(response.data.analysis_data)))
      }
      setError('')
    } catch (err) {
      setError('Failed to load analysis result')
      console.error(err)
    } finally {
      setLoading(false)
    }
  }

  const handleSelectResult = (result) => {
    setSelectedResult(result)
    setEditingData(JSON.parse(JSON.stringify(result.analysis_data)))
    setError('')
    setSuccess('')
  }

  const handleFieldChange = (path, value) => {
    const newData = JSON.parse(JSON.stringify(editingData))
    const keys = path.split('.')
    let current = newData
    
    for (let i = 0; i < keys.length - 1; i++) {
      if (!current[keys[i]]) {
        current[keys[i]] = {}
      }
      current = current[keys[i]]
    }
    
    current[keys[keys.length - 1]] = value
    setEditingData(newData)
  }

  const handleArrayItemChange = (path, index, value) => {
    const newData = JSON.parse(JSON.stringify(editingData))
    const keys = path.split('.')
    let current = newData
    
    for (const key of keys) {
      current = current[key]
    }
    
    if (Array.isArray(current)) {
      current[index] = value
    }
    setEditingData(newData)
  }

  const handleSave = async () => {
    if (!selectedResult || !editingData) return
    
    try {
      setSaving(true)
      setError('')
      await apiService.updateAnalysisResult(selectedResult.id, editingData)
      setSuccess('Analysis result saved successfully!')
      
      // Refresh the result
      await fetchResultForPhone(selectedResult.phone_number)
    } catch (err) {
      setError(err.response?.data?.detail || 'Failed to save analysis result')
    } finally {
      setSaving(false)
    }
  }

  const renderEditableField = (label, path, value, type = 'text') => {
    if (type === 'textarea') {
      return (
        <div className="form-field">
          <label>{label}</label>
          <textarea
            value={value || ''}
            onChange={(e) => handleFieldChange(path, e.target.value)}
            rows={4}
          />
        </div>
      )
    }
    
    return (
      <div className="form-field">
        <label>{label}</label>
        <input
          type={type}
          value={value || ''}
          onChange={(e) => handleFieldChange(path, e.target.value)}
        />
      </div>
    )
  }

  const renderSymptoms = () => {
    if (!editingData?.symptoms || !Array.isArray(editingData.symptoms)) return null
    
    return (
      <div className="section-card">
        <h3>Symptoms</h3>
        {editingData.symptoms.map((symptom, index) => (
          <div key={index} className="symptom-card">
            <h4>Symptom {index + 1}</h4>
            {renderEditableField('Name', `symptoms.${index}.name`, symptom.name)}
            {renderEditableField('Duration (days)', `symptoms.${index}.duration_days`, symptom.duration_days, 'number')}
            {renderEditableField('Severity', `symptoms.${index}.severity`, symptom.severity)}
            {renderEditableField('Type', `symptoms.${index}.type`, symptom.type)}
            {renderEditableField('Onset Description', `symptoms.${index}.onset_description`, symptom.onset_description, 'textarea')}
          </div>
        ))}
      </div>
    )
  }

  const renderTriage = () => {
    if (!editingData?.triage) return null
    
    return (
      <div className="section-card">
        <h3>Triage Assessment</h3>
        {renderEditableField('Level', 'triage.level', editingData.triage.level)}
        {renderEditableField('Explanation', 'triage.explanation', editingData.triage.explanation, 'textarea')}
        {renderEditableField('Recommended Action Window', 'triage.recommended_action_window', editingData.triage.recommended_action_window)}
      </div>
    )
  }

  const renderDiagnosis = () => {
    if (!editingData?.differential_diagnosis || !Array.isArray(editingData.differential_diagnosis)) return null
    
    return (
      <div className="section-card">
        <h3>Differential Diagnosis</h3>
        {editingData.differential_diagnosis.map((diag, index) => (
          <div key={index} className="diagnosis-card">
            <h4>{index + 1}. {diag.condition || 'Unknown Condition'}</h4>
            {renderEditableField('Condition', `differential_diagnosis.${index}.condition`, diag.condition)}
            {renderEditableField('Confidence', `differential_diagnosis.${index}.confidence`, diag.confidence)}
            {renderEditableField('Rationale', `differential_diagnosis.${index}.rationale`, diag.rationale, 'textarea')}
          </div>
        ))}
      </div>
    )
  }

  const renderRecommendations = () => {
    if (!editingData?.recommendations) return null
    
    return (
      <div className="section-card">
        <h3>Recommendations</h3>
        <div className="recommendations-section">
          <h4>Patient Recommendations</h4>
          {editingData.recommendations.patient_recommendations?.map((rec, index) => (
            <div key={index} className="recommendation-item">
              <textarea
                value={rec || ''}
                onChange={(e) => {
                  const newRecs = [...(editingData.recommendations.patient_recommendations || [])]
                  newRecs[index] = e.target.value
                  handleFieldChange('recommendations.patient_recommendations', newRecs)
                }}
                rows={2}
              />
            </div>
          ))}
        </div>
        <div className="recommendations-section">
          <h4>Provider Recommendations</h4>
          {editingData.recommendations.provider_recommendations?.map((rec, index) => (
            <div key={index} className="recommendation-item">
              <textarea
                value={rec || ''}
                onChange={(e) => {
                  const newRecs = [...(editingData.recommendations.provider_recommendations || [])]
                  newRecs[index] = e.target.value
                  handleFieldChange('recommendations.provider_recommendations', newRecs)
                }}
                rows={2}
              />
            </div>
          ))}
        </div>
      </div>
    )
  }

  if (loading && !selectedResult) {
    return (
      <div className="analysis-container">
        <div className="loading">Loading analysis results...</div>
      </div>
    )
  }

  return (
    <div className="analysis-container">
      <header className="analysis-header">
        <h1>Patient Analysis Results</h1>
        <div className="header-actions">
          <span className="user-name">Welcome, {user?.email}</span>
          <button onClick={() => navigate('/dashboard')} className="nav-button">
            Dashboard
          </button>
          <button onClick={() => navigate('/reports')} className="nav-button">
            Reports
          </button>
          <button onClick={logout} className="logout-button">
            Logout
          </button>
        </div>
      </header>

      <main className="analysis-content">
        <div className="analysis-layout">
          {/* Left Sidebar - Results List */}
          <div className="results-sidebar">
            <h2>All Results</h2>
            <button onClick={fetchResults} className="refresh-btn">Refresh</button>
            {error && <div className="error-message">{error}</div>}
            {success && <div className="success-message">{success}</div>}
            
            <div className="results-list">
              {results.length === 0 ? (
                <div className="no-results">No analysis results found</div>
              ) : (
                results.map((result) => (
                  <div
                    key={result.id}
                    className={`result-item ${selectedResult?.id === result.id ? 'active' : ''}`}
                    onClick={() => handleSelectResult(result)}
                  >
                    <div className="result-phone">{result.phone_number}</div>
                    <div className="result-meta">
                      <span className={`status-badge status-${result.status}`}>
                        {result.status}
                      </span>
                      {result.is_edited && <span className="edited-badge">Edited</span>}
                    </div>
                    <div className="result-date">
                      {new Date(result.created_at).toLocaleDateString()}
                    </div>
                  </div>
                ))
              )}
            </div>
          </div>

          {/* Main Content - Edit Form */}
          <div className="analysis-editor">
            {selectedResult ? (
              <>
                <div className="editor-header">
                  <h2>Editing: {selectedResult.phone_number}</h2>
                  <div className="editor-actions">
                    <button onClick={handleSave} disabled={saving} className="save-button">
                      {saving ? 'Saving...' : 'Save Changes'}
                    </button>
                  </div>
                </div>

                {editingData && (
                  <div className="editor-content">
                    {/* Patient Info */}
                    <div className="section-card">
                      <h3>Patient Information</h3>
                      {renderEditableField('Patient ID', 'patient_id', editingData.patient_id)}
                      {renderEditableField('Pseudo ID', 'pseudo_id', editingData.pseudo_id)}
                      {renderEditableField('Language', 'language', editingData.language)}
                    </div>

                    {/* Symptoms */}
                    {renderSymptoms()}

                    {/* Triage */}
                    {renderTriage()}

                    {/* Diagnosis */}
                    {renderDiagnosis()}

                    {/* Recommendations */}
                    {renderRecommendations()}

                    {/* Risk Scores */}
                    {editingData.risk_scores && (
                      <div className="section-card">
                        <h3>Risk Scores</h3>
                        {renderEditableField('Sepsis Risk Score', 'risk_scores.sepsis_risk_score', editingData.risk_scores.sepsis_risk_score, 'number')}
                        {renderEditableField('Cardiac Flag', 'risk_scores.cardiac_flag', editingData.risk_scores.cardiac_flag)}
                        {renderEditableField('Dehydration Risk', 'risk_scores.dehydration_risk', editingData.risk_scores.dehydration_risk)}
                      </div>
                    )}

                    {/* Red Flags */}
                    {editingData.red_flags && Array.isArray(editingData.red_flags) && (
                      <div className="section-card">
                        <h3>Red Flags</h3>
                        {editingData.red_flags.map((flag, index) => (
                          <div key={index} className="red-flag-item">
                            <textarea
                              value={flag || ''}
                              onChange={(e) => {
                                const newFlags = [...editingData.red_flags]
                                newFlags[index] = e.target.value
                                handleFieldChange('red_flags', newFlags)
                              }}
                              rows={2}
                            />
                          </div>
                        ))}
                      </div>
                    )}
                  </div>
                )}
              </>
            ) : (
              <div className="no-selection">
                <div className="no-selection-content">
                  <h2>Select a result to edit</h2>
                  <p>Choose an analysis result from the sidebar to view and edit</p>
                </div>
              </div>
            )}
          </div>
        </div>
      </main>
    </div>
  )
}

export default AnalysisResults

