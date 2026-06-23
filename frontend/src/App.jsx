import { useState, useRef, useEffect } from 'react';
import * as XLSX from 'xlsx';
import './index.css';

function App() {
  const [testCase, setTestCase] = useState('Create a new prospect Account and add a related Contact');
  const [isGenerating, setIsGenerating] = useState(false);
  const [agentStatuses, setAgentStatuses] = useState({
    planner: 'idle',
    validator: 'idle',
    retriever: 'idle',
    knowledge_retriever: 'idle',
    decomposer: 'idle',
    aggregator: 'idle'
  });
  const [finalOutput, setFinalOutput] = useState('');
  const [editedOutput, setEditedOutput] = useState('');
  const [isEditing, setIsEditing] = useState(false);
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [liveLog, setLiveLog] = useState('');
  const [isCopied, setIsCopied] = useState(false);
  const [toast, setToast] = useState({ show: false, message: '', type: 'success' });
  
  // History and Sidebar states
  const [historyCases, setHistoryCases] = useState([]);
  const [selectedHistoryCase, setSelectedHistoryCase] = useState(null);

  // Modal and Table states
  const [showTestDataModal, setShowTestDataModal] = useState(false);

  // Feature File states
  const [featureFileContent, setFeatureFileContent] = useState('');
  const [isGeneratingFeature, setIsGeneratingFeature] = useState(false);
  const [isFeatureExpanded, setIsFeatureExpanded] = useState(false);
  const [isStepsExpanded, setIsStepsExpanded] = useState(true);
  const [tableColumns, setTableColumns] = useState([]);
  const [tableRows, setTableRows] = useState([]);
  const [invalidColumns, setInvalidColumns] = useState([]);

  const eventSourceRef = useRef(null);
  const toastTimeoutRef = useRef(null);
  const fileInputRef = useRef(null);

  const [sidebarWidth, setSidebarWidth] = useState(280);
  const isResizing = useRef(false);

  useEffect(() => {
    fetchHistory();
  }, []);

  async function fetchHistory() {
    try {
      const res = await fetch('http://localhost:8000/api/test-cases');
      if (res.ok) {
        const data = await res.json();
        setHistoryCases(data);
      }
    } catch (e) {
      console.error("Failed to load history", e);
    }
  }

  const startResizing = (e) => {
    isResizing.current = true;
    document.addEventListener('mousemove', handleMouseMove);
    document.addEventListener('mouseup', handleMouseUp);
    document.body.style.cursor = 'col-resize';
    document.body.style.userSelect = 'none'; // Prevent text selection while dragging
  };

  const handleMouseMove = (e) => {
    if (!isResizing.current) return;
    const newWidth = Math.max(200, Math.min(e.clientX, 600));
    setSidebarWidth(newWidth);
  };

  const handleMouseUp = () => {
    if (isResizing.current) {
      isResizing.current = false;
      document.removeEventListener('mousemove', handleMouseMove);
      document.removeEventListener('mouseup', handleMouseUp);
      document.body.style.cursor = 'default';
      document.body.style.userSelect = 'auto';
    }
  };

  const showToast = (message, type = 'success') => {
    if (toastTimeoutRef.current) clearTimeout(toastTimeoutRef.current);
    setToast({ show: true, message, type });
    toastTimeoutRef.current = setTimeout(() => {
      setToast({ show: false, message: '', type: 'success' });
    }, 4000);
  };

  const deleteTestCase = async (e, hc) => {
    e.stopPropagation();
    if (!window.confirm("Are you sure you want to delete this test case?")) return;

    try {
      const res = await fetch(`http://localhost:8000/api/test-cases/${encodeURIComponent(hc.test_case)}`, {
        method: 'DELETE'
      });
      if (res.ok) {
        showToast('Test case deleted.', 'success');
        if (selectedHistoryCase?.test_case === hc.test_case) {
          setSelectedHistoryCase(null);
          setFinalOutput('');
          setEditedOutput('');
          setTestCase('');
        }
        fetchHistory();
      } else {
        showToast('Failed to delete test case.', 'error');
      }
    } catch (err) {
      showToast('Connection error.', 'error');
    }
  };

  const handleSelectHistory = async (hc) => {
    setSelectedHistoryCase(hc);
    setTestCase(hc.test_case);
    const flow = hc.approved_flow || hc.original_output;
    setFinalOutput(flow);
    setEditedOutput(flow);
    setIsEditing(false);
    setLiveLog(`Loaded past test case: ${hc.test_case}\n`);
    
    setFeatureFileContent('');
    setIsFeatureExpanded(!!hc.feature_file_path);
    setIsStepsExpanded(!hc.feature_file_path);
    
    if (hc.feature_file_path) {
      try {
        const res = await fetch(`http://localhost:8000/api/features/${hc.feature_file_path}`);
        if (res.ok) {
          const data = await res.json();
          setFeatureFileContent(data.content);
        }
      } catch (err) {
        console.error("Failed to fetch feature file", err);
      }
    }
    
    // reset statuses
    setAgentStatuses({
      planner: 'done',
      validator: 'done',
      retriever: 'done',
      knowledge_retriever: 'done',
      decomposer: 'done',
      aggregator: 'done'
    });

    if (hc.test_data_path) {
      try {
        const res = await fetch(`http://localhost:8000/api/test-data/${hc.test_data_path}`);
        if (res.ok) {
          const arrayBuffer = await res.arrayBuffer();
          const workbook = XLSX.read(arrayBuffer, { type: 'array' });
          const firstSheet = workbook.Sheets[workbook.SheetNames[0]];
          const data = XLSX.utils.sheet_to_json(firstSheet, { defval: '' });
          
          if (data.length > 0) {
            const cols = Object.keys(data[0]);
            setTableColumns(cols);
            setTableRows(data);
          } else {
            // Empty sheet, extract columns from flow
            extractColumnsAndShowModal(flow, false);
          }
        }
      } catch (e) {
        console.error("Failed to load test data", e);
      }
    } else {
      setTableColumns([]);
      setTableRows([]);
    }
  };

  const handleGenerateFeature = async () => {
    if (!finalOutput) return;
    setIsGeneratingFeature(true);
    setFeatureFileContent('Generating...');
    
    try {
      const res = await fetch('http://localhost:8000/api/generate-feature', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          test_case: testCase,
          detailed_steps: finalOutput
        })
      });
      const data = await res.json();
      if (res.ok) {
        setFeatureFileContent(data.feature_file);
        setIsFeatureExpanded(true);
      } else {
        setFeatureFileContent('');
        showToast('Failed to generate feature file.', 'error');
      }
    } catch (err) {
      setFeatureFileContent('');
      showToast('Connection error.', 'error');
    } finally {
      setIsGeneratingFeature(false);
    }
  };

  const handleSaveFeature = async () => {
    if (!featureFileContent || featureFileContent === 'Generating...') return;
    
    try {
      const res = await fetch('http://localhost:8000/api/save-feature', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          test_case: testCase,
          feature_content: featureFileContent
        })
      });
      if (res.ok) {
        showToast('Feature file saved!', 'success');
        fetchHistory(); // Refresh to update the feature_file_path in local state
      } else {
        showToast('Failed to save feature file.', 'error');
      }
    } catch (err) {
      showToast('Connection error.', 'error');
    }
  };

  const startGeneration = () => {
    if (isGenerating) return;

    setIsGenerating(true);
    setFinalOutput('');
    setEditedOutput('');
    setIsEditing(false);
    setSelectedHistoryCase(null);
    setTableColumns([]);
    setTableRows([]);
    setLiveLog('Initializing workflow...\n');
    setAgentStatuses({
      planner: 'running',
      validator: 'idle',
      retriever: 'idle',
      knowledge_retriever: 'idle',
      decomposer: 'idle',
      aggregator: 'idle'
    });

    if (eventSourceRef.current) {
      eventSourceRef.current.close();
    }

    const url = `http://localhost:8000/api/stream?test_case=${encodeURIComponent(testCase)}`;
    const eventSource = new EventSource(url);
    eventSourceRef.current = eventSource;

    eventSource.addEventListener('status', (e) => {
      const data = JSON.parse(e.data);
      setLiveLog((prev) => prev + `[System] ${data.step}\n`);
    });

    eventSource.addEventListener('node_update', (e) => {
      const data = JSON.parse(e.data);
      const agent = data.agent;
      const summary = data.summary || 'Task completed.';

      setLiveLog((prev) => prev + `[${agent.toUpperCase()}] ${summary}\n`);

      setAgentStatuses((prev) => {
        const nextState = { ...prev };
        nextState[agent] = 'done';

        // Move to next agent
        if (agent === 'planner') nextState.validator = 'running';
        if (agent === 'validator') nextState.retriever = 'running';
        if (agent === 'retriever') nextState.knowledge_retriever = 'running';
        if (agent === 'knowledge_retriever') nextState.decomposer = 'running';
        if (agent === 'decomposer') nextState.aggregator = 'running';

        return nextState;
      });

      if (agent === 'aggregator' && data.update && data.update.final_output) {
        setFinalOutput(data.update.final_output);
        setEditedOutput(data.update.final_output);
        setSelectedHistoryCase({ test_case: testCase, original_output: data.update.final_output });
        setHistoryCases(prev => {
          const exists = prev.find(hc => hc.test_case === testCase);
          if (!exists) {
            return [...prev, { test_case: testCase, original_output: data.update.final_output }];
          } else {
            return prev.map(hc => hc.test_case === testCase ? { ...hc, original_output: data.update.final_output } : hc);
          }
        });
      }
    });

    eventSource.addEventListener('done', (e) => {
      setLiveLog((prev) => prev + `[System] Workflow completed successfully.\n`);
      setIsGenerating(false);
      eventSource.close();
      // Removed fetchHistory() here so it doesn't overwrite the temporarily added sidebar item
    });

    eventSource.addEventListener('error', (e) => {
      setLiveLog((prev) => prev + `[Error] Stream closed or failed.\n`);
      setIsGenerating(false);
      eventSource.close();
    });
  };

  const copyToClipboard = () => {
    navigator.clipboard.writeText(isEditing ? editedOutput : finalOutput);
    setIsCopied(true);
    setTimeout(() => setIsCopied(false), 2000);
  };

  const submitFeedback = async (isApprovedWithoutEdit = false) => {
    setIsSubmitting(true);
    try {
      const response = await fetch('http://localhost:8000/api/feedback', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          test_case: testCase,
          original_output: finalOutput,
          edited_output: isApprovedWithoutEdit ? finalOutput : editedOutput
        })
      });
      if (response.ok) {
        showToast(
          isApprovedWithoutEdit
            ? '✅ Flow approved! Thank you for your feedback.'
            : '🧠 Thank you! The agent will learn from your corrections.',
          'success'
        );
        if (!isApprovedWithoutEdit) {
            setFinalOutput(editedOutput);
        }
        setIsEditing(false);
        fetchHistory();
      } else {
        showToast('Failed to save feedback. Please try again.', 'error');
      }
    } catch (e) {
      showToast('Connection error. Please check the server.', 'error');
    }
    setIsSubmitting(false);
  };

  // --- Test Data Modal Logic ---
  const extractColumnsAndShowModal = (textToParse, showModal = true) => {
    // Extract everything between ""
    const regex = /"([^"]+)"/g;
    let match;
    const extractedCols = new Set();
    while ((match = regex.exec(textToParse)) !== null) {
      // Replace spaces and special chars with _
      const colName = match[1].replace(/[^a-zA-Z0-9]/g, '_');
      if (colName) extractedCols.add(colName);
    }
    
    if (extractedCols.size > 0) {
      const cols = Array.from(extractedCols);
      setTableColumns(cols);
      // Ensure existing rows conform to new columns, else reset
      if (tableRows.length === 0) {
        const emptyRow = {};
        cols.forEach(c => emptyRow[c] = '');
        setTableRows([emptyRow]);
      }
    } else if (tableColumns.length === 0) {
      setTableColumns(['Default_Column']);
      setTableRows([{'Default_Column': ''}]);
    }

    if (showModal) {
      setShowTestDataModal(true);
    }
  };

  const handleFileUpload = (e) => {
    const file = e.target.files[0];
    if (!file) return;

    const reader = new FileReader();
    reader.onload = (evt) => {
      const bstr = evt.target.result;
      const wb = XLSX.read(bstr, { type: 'binary' });
      const wsname = wb.SheetNames[0];
      const ws = wb.Sheets[wsname];
      const data = XLSX.utils.sheet_to_json(ws, { defval: '' });
      
      if (data.length > 0) {
        const uploadedCols = Object.keys(data[0]);
        // Validate against expected columns
        const invalid = uploadedCols.filter(col => !tableColumns.includes(col));
        setInvalidColumns(invalid);
        
        if (invalid.length > 0) {
          showToast(`Validation Error: Mismatched columns detected.`, 'error');
        } else {
          setInvalidColumns([]);
          showToast('Data uploaded successfully!', 'success');
        }
        
        // Merge columns to display what was uploaded
        const mergedCols = [...new Set([...tableColumns, ...uploadedCols])];
        setTableColumns(mergedCols);
        setTableRows(data);
      }
    };
    reader.readAsBinaryString(file);
    if (fileInputRef.current) fileInputRef.current.value = ''; // Reset
  };

  const addRow = () => {
    const newRow = {};
    tableColumns.forEach(c => newRow[c] = '');
    setTableRows([...tableRows, newRow]);
  };

  const updateCell = (rowIndex, column, value) => {
    const newRows = [...tableRows];
    newRows[rowIndex][column] = value;
    setTableRows(newRows);
  };

  const deleteRow = (rowIndex) => {
    const newRows = [...tableRows];
    newRows.splice(rowIndex, 1);
    setTableRows(newRows);
  };

  const exportTable = () => {
    const ws = XLSX.utils.json_to_sheet(tableRows, { header: tableColumns });
    const wb = XLSX.utils.book_new();
    XLSX.utils.book_append_sheet(wb, ws, "TestData");
    XLSX.writeFile(wb, "test_data.xlsx");
  };

  const saveTestData = async () => {
    if (invalidColumns.length > 0) {
      showToast('Cannot save with invalid columns. Fix errors first.', 'error');
      return;
    }
    
    // Upload to backend
    const ws = XLSX.utils.json_to_sheet(tableRows, { header: tableColumns });
    const csvContent = XLSX.utils.sheet_to_csv(ws);
    const blob = new Blob([csvContent], { type: 'text/csv;charset=utf-8;' });
    
    const formData = new FormData();
    formData.append('test_case', testCase);
    formData.append('file', blob, 'test_data.csv');

    try {
      const res = await fetch('http://localhost:8000/api/test-data', {
        method: 'POST',
        body: formData
      });
      if (res.ok) {
        showToast('Test data saved and mapped!', 'success');
        setShowTestDataModal(false);
        fetchHistory(); // Refresh history
      } else {
        showToast('Failed to save test data.', 'error');
      }
    } catch (e) {
      showToast('Connection error.', 'error');
    }
  };

  return (
    <div className="app-layout">
      {/* Sidebar for History */}
      <div className="sidebar glass-panel" style={{ width: sidebarWidth }}>
        <div className="sidebar-resizer" onMouseDown={startResizing} />
        <h3>Generated Test Cases</h3>
        {historyCases.map((hc, idx) => (
          <div 
            key={idx} 
            className={`sidebar-item ${selectedHistoryCase?.test_case === hc.test_case ? 'active' : ''}`}
            onClick={() => handleSelectHistory(hc)}
            title={hc.test_case}
            style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}
          >
            <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{hc.test_case}</span>
            <button 
              className="delete-icon-btn"
              onClick={(e) => deleteTestCase(e, hc)}
              title="Delete Test Case"
            >
              ×
            </button>
          </div>
        ))}
        {historyCases.length === 0 && <div style={{color: 'var(--text-muted)', fontSize: '0.85rem'}}>No history found.</div>}
      </div>

      {/* Main Content */}
      <div className="main-content-wrapper">
        <div className="app-container">
          <header className="header">
            <div className="logo-text">autoBOT.AI</div>
          </header>

          <main className="main-content">
            <div className="input-section glass-panel">
              <h2>Input Test Case</h2>
              <textarea
                value={testCase}
                onChange={(e) => setTestCase(e.target.value)}
                disabled={isGenerating}
                placeholder="Enter high-level test case..."
                rows={4}
              />
              <button
                className="generate-btn"
                onClick={startGeneration}
                disabled={isGenerating || !testCase.trim()}
              >
                {isGenerating ? 'Generating...' : 'Generate UI Steps'}
              </button>
            </div>

            <div className="progress-section glass-panel">
              <h2>Agent Workflow</h2>
              <div className="agents-grid">
                {Object.keys(agentStatuses).map((agent) => (
                  <div key={agent} className={`agent-card ${agentStatuses[agent]}`}>
                    <div className="agent-icon">
                      {agent === 'planner' && '📋'}
                      {agent === 'validator' && '✅'}
                      {agent === 'retriever' && '🔍'}
                      {agent === 'knowledge_retriever' && '🧠'}
                      {agent === 'decomposer' && '⚙️'}
                      {agent === 'aggregator' && '📝'}
                    </div>
                    <div className="agent-name">{agent === 'knowledge_retriever' ? 'Knowledge' : agent.charAt(0).toUpperCase() + agent.slice(1)}</div>
                    <div className="agent-status">{agentStatuses[agent]}</div>
                  </div>
                ))}
              </div>
              <div className="live-log">
                <pre>{liveLog}</pre>
              </div>
            </div>

            {finalOutput && (
              <div className="output-section glass-panel fade-in">
                <div 
                  className="output-header" 
                  style={{ cursor: 'pointer', marginBottom: isStepsExpanded ? '1rem' : '0' }}
                  onClick={() => setIsStepsExpanded(!isStepsExpanded)}
                >
                  <h2 style={{ margin: 0, display: 'flex', alignItems: 'center', gap: '0.5rem' }}>
                    Final Test Case Steps <span style={{ fontSize: '0.8rem' }}>{isStepsExpanded ? '▼' : '▶'}</span>
                  </h2>
                  <div style={{ display: 'flex', gap: '10px' }} onClick={e => e.stopPropagation()}>
                    <button 
                      className="copy-btn" 
                      onClick={() => extractColumnsAndShowModal(isEditing ? editedOutput : finalOutput)}
                    >
                      Add/View Test Data
                    </button>
                    <button className={`copy-btn ${isCopied ? 'copied' : ''}`} onClick={copyToClipboard}>
                      {isCopied ? 'Copied!' : 'Copy'}
                    </button>
                  </div>
                </div>
                
                {isStepsExpanded && (
                  <div className="accordion-content fade-in">
                    {isEditing ? (
                      <textarea 
                        className="edit-textarea"
                        value={editedOutput}
                        onChange={(e) => setEditedOutput(e.target.value)}
                        rows={12}
                      />
                    ) : (
                      <pre className="final-output">{finalOutput}</pre>
                    )}

                    <div className="feedback-actions">
                      {isEditing ? (
                        <>
                          <button className="cancel-btn" onClick={() => { setIsEditing(false); setEditedOutput(finalOutput); }}>Cancel</button>
                          <button className="approve-btn" disabled={isSubmitting} onClick={() => submitFeedback(false)}>
                            {isSubmitting ? "Saving..." : "Save & Teach Agent"}
                          </button>
                        </>
                      ) : (
                        <>
                          <button className="edit-btn" onClick={() => setIsEditing(true)}>Edit Flow</button>
                          <button className="approve-btn" disabled={isSubmitting} onClick={() => submitFeedback(true)}>
                            Approve
                          </button>
                        </>
                      )}
                    </div>
                  </div>
                )}

                {/* Feature File Section */}
                <div 
                  className="output-header" 
                  style={{ cursor: 'pointer', marginTop: '1.5rem', marginBottom: isFeatureExpanded ? '1rem' : '0', borderTop: '1px solid var(--border)', paddingTop: '1.5rem' }}
                  onClick={() => setIsFeatureExpanded(!isFeatureExpanded)}
                >
                  <h2 style={{ margin: 0, display: 'flex', alignItems: 'center', gap: '0.5rem' }}>
                    BDD Feature File <span style={{ fontSize: '0.8rem' }}>{isFeatureExpanded ? '▼' : '▶'}</span>
                  </h2>
                  <div style={{ display: 'flex', gap: '10px' }} onClick={e => e.stopPropagation()}>
                    <button 
                      className="copy-btn" 
                      onClick={handleGenerateFeature}
                      disabled={isGeneratingFeature}
                    >
                      {isGeneratingFeature ? 'Generating...' : (featureFileContent ? 'Regenerate' : 'Convert to Feature File')}
                    </button>
                  </div>
                </div>

                {isFeatureExpanded && (
                  <div className="accordion-content fade-in">
                    {featureFileContent ? (
                      <>
                        <textarea 
                          className="edit-textarea"
                          value={featureFileContent}
                          onChange={(e) => setFeatureFileContent(e.target.value)}
                          rows={15}
                          style={{ fontFamily: 'monospace' }}
                        />
                        <div className="feedback-actions">
                          <button className="approve-btn" onClick={handleSaveFeature}>
                            Save Feature File
                          </button>
                        </div>
                      </>
                    ) : (
                      <div style={{ color: 'var(--text-muted)', fontStyle: 'italic', padding: '1rem 0' }}>
                        No feature file generated yet. Click "Convert to Feature File".
                      </div>
                    )}
                  </div>
                )}
              </div>
            )}
          </main>

          {/* Test Data Modal */}
          {showTestDataModal && (
            <div className="modal-overlay" onClick={() => setShowTestDataModal(false)}>
              <div className="modal-content fade-in" onClick={e => e.stopPropagation()}>
                <div className="modal-header">
                  <h2>Test Data Manager</h2>
                  <button className="toast-close" onClick={() => setShowTestDataModal(false)}>×</button>
                </div>

                <div className="modal-actions" style={{ marginBottom: '1rem' }}>
                  <div>
                    <input 
                      type="file" 
                      accept=".csv, .xlsx, .xls" 
                      onChange={handleFileUpload} 
                      ref={fileInputRef}
                      style={{ display: 'none' }}
                    />
                    <button className="edit-btn" onClick={() => fileInputRef.current.click()}>
                      Upload Excel/CSV
                    </button>
                  </div>
                  <div className="modal-actions-right">
                    <button className="edit-btn" onClick={exportTable}>Export Excel</button>
                    <button className="edit-btn" onClick={addRow}>Add Row</button>
                  </div>
                </div>

                <div className="data-table-container">
                  <table className="data-table">
                    <thead>
                      <tr>
                        {tableColumns.map(col => (
                          <th key={col} className={invalidColumns.includes(col) ? 'error-col' : ''}>
                            {col}
                          </th>
                        ))}
                        <th>Actions</th>
                      </tr>
                    </thead>
                    <tbody>
                      {tableRows.map((row, rowIndex) => (
                        <tr key={rowIndex}>
                          {tableColumns.map(col => (
                            <td key={col} className={invalidColumns.includes(col) ? 'error-col' : ''}>
                              <input 
                                type="text" 
                                value={row[col] !== undefined ? row[col] : ''}
                                onChange={(e) => updateCell(rowIndex, col, e.target.value)}
                              />
                            </td>
                          ))}
                          <td>
                            <button className="delete-btn" title="Delete Row" onClick={() => deleteRow(rowIndex)}>
                              Delete
                            </button>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>

                <div style={{ display: 'flex', justifyContent: 'flex-end', gap: '1rem' }}>
                  <button className="cancel-btn" onClick={() => setShowTestDataModal(false)}>Cancel</button>
                  <button className="approve-btn" onClick={saveTestData}>Save Test Data</button>
                </div>
              </div>
            </div>
          )}

          {toast.show && (
            <div className={`toast-notification ${toast.type}`}>
              <span className="toast-message">{toast.message}</span>
              <button className="toast-close" onClick={() => setToast({ show: false, message: '', type: 'success' })}>×</button>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}

export default App;
