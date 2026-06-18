import { useState, useRef, useEffect } from 'react';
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
  const eventSourceRef = useRef(null);
  const toastTimeoutRef = useRef(null);

  const showToast = (message, type = 'success') => {
    if (toastTimeoutRef.current) clearTimeout(toastTimeoutRef.current);
    setToast({ show: true, message, type });
    toastTimeoutRef.current = setTimeout(() => {
      setToast({ show: false, message: '', type: 'success' });
    }, 4000);
  };

  const startGeneration = () => {
    if (isGenerating) return;

    setIsGenerating(true);
    setFinalOutput('');
    setEditedOutput('');
    setIsEditing(false);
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
      }
    });

    eventSource.addEventListener('done', (e) => {
      setLiveLog((prev) => prev + `[System] Workflow completed successfully.\n`);
      setIsGenerating(false);
      eventSource.close();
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
      } else {
        showToast('Failed to save feedback. Please try again.', 'error');
      }
    } catch (e) {
      showToast('Connection error. Please check the server.', 'error');
    }
    setIsSubmitting(false);
  };

  return (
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
            <div className="output-header">
              <h2>Final Test Case</h2>
              <button className={`copy-btn ${isCopied ? 'copied' : ''}`} onClick={copyToClipboard}>
                {isCopied ? 'Copied!' : 'Copy'}
              </button>
            </div>
            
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
      </main>

      {toast.show && (
        <div className={`toast-notification ${toast.type}`}>
          <span className="toast-message">{toast.message}</span>
          <button className="toast-close" onClick={() => setToast({ show: false, message: '', type: 'success' })}>×</button>
        </div>
      )}
    </div>
  );
}

export default App;
