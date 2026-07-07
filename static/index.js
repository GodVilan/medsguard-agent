document.addEventListener('DOMContentLoaded', () => {
  const scheduleList = document.getElementById('schedule-list');
  const logsList = document.getElementById('logs-list');
  const consoleForm = document.getElementById('console-form');
  const statementInput = document.getElementById('statement-input');
  const outputDisplay = document.getElementById('output-display');
  const timelineSteps = document.querySelectorAll('.timeline-step');
  
  let authToken = localStorage.getItem('auth_token') || null;

  async function initAuth() {
    if (!authToken) {
      console.warn("No auth token found. Run python mint_token.py and set localStorage.setItem('auth_token', '<token>') to use the UI.");
    }
  }

  function getAuthHeaders() {
    return authToken ? { 'Authorization': `Bearer ${authToken}` } : {};
  }

  // Load Active Schedules
  async function loadSchedule() {
    try {
      const response = await fetch('/api/schedule', { headers: getAuthHeaders() });
      if (!response.ok) throw new Error('Failed to load schedule');
      const data = await response.json();
      
      scheduleList.innerHTML = data.map(item => `
        <div class="schedule-card">
          <div class="med-info">
            <h4>${escapeHTML(item.medication)}</h4>
            <p>Dosage: ${escapeHTML(item.dosage)}</p>
          </div>
          <div class="med-time">${escapeHTML(item.scheduled_time)}</div>
        </div>
      `).join('');
    } catch (e) {
      scheduleList.innerHTML = `<div class="loading" style="color: var(--accent-red)">Error loading schedules: ${escapeHTML(e.message)}</div>`;
    }
  }

  // Load HMAC-Signed Logs
  async function loadLogs() {
    try {
      const response = await fetch('/api/logs', { headers: getAuthHeaders() });
      if (!response.ok) throw new Error('Failed to load logs');
      const data = await response.json();
      
      if (data.length === 0) {
        logsList.innerHTML = '<div class="loading">No logs recorded yet.</div>';
        return;
      }
      
      logsList.innerHTML = data.map(log => {
        const timeLocal = new Date(log.timestamp).toLocaleString();
        return `
          <div class="log-item">
            <div class="log-header">
              <span class="log-med">${escapeHTML(log.medication)}</span>
              <span class="log-status status-${escapeHTML(log.status)}">${escapeHTML(log.status)}</span>
            </div>
            <div class="log-time">${timeLocal}</div>
            <div class="log-hash" title="${escapeHTML(log.integrity_hash)}">HMAC: ${escapeHTML(log.integrity_hash)}</div>
          </div>
        `;
      }).join('');
    } catch (e) {
      logsList.innerHTML = `<div class="loading" style="color: var(--accent-red)">Error loading logs: ${escapeHTML(e.message)}</div>`;
    }
  }

  // Reset all steps to initial state
  function resetTimeline() {
    timelineSteps.forEach(step => {
      step.className = 'timeline-step';
      step.querySelector('p').textContent = 'Waiting...';
    });
    // First step starts as waiting
    document.getElementById('step-Ingestion').querySelector('p').textContent = 'Waiting for request...';
  }

  // Animate the pipeline execution
  async function animatePipeline(trajectory, finalStatus, errorMessage) {
    for (const stepInfo of trajectory) {
      const stepNode = document.getElementById(`step-${stepInfo.step}`);
      if (!stepNode) continue;

      // Make step active/running
      stepNode.className = 'timeline-step running';
      stepNode.querySelector('p').textContent = stepInfo.details || 'Processing...';
      
      // Artificial delay to let user see each stage lighting up in the UI (micro-animations)
      await sleep(600);

      // Finish step
      if (stepInfo.status === 'completed') {
        stepNode.className = 'timeline-step completed';
      } else {
        stepNode.className = 'timeline-step failed';
        stepNode.querySelector('p').textContent = stepInfo.details || 'Step execution failed.';
        break; // Stop animating on failure
      }
    }
  }

  // Render Custom Component Card
  // Note: a2ui-* CSS classes are preserved as cosmetic-internal to avoid breaking index.css selectors.
  function renderCustomCard(layout) {
    if (layout.component !== 'Card') {
      outputDisplay.innerHTML = `<div class="output-placeholder">Unknown UI Component: ${escapeHTML(layout.component)}</div>`;
      return;
    }

    const properties = layout.properties || {};
    const title = properties.title || 'Notification';
    const description = properties.description || '';
    const variant = properties.variant || 'default';
    const children = layout.children || [];

    const childrenHTML = children.map(child => {
      const childProps = child.properties || {};
      const label = childProps.label || '';
      const value = childProps.value || '';
      
      if (child.component === 'Metric' || child.component === 'Timestamp') {
        return `
          <div class="a2ui-row">
            <span class="a2ui-label">${escapeHTML(label)}</span>
            <span class="a2ui-val">${escapeHTML(value)}</span>
          </div>
        `;
      } else if (child.component === 'StatusBadge') {
        return `
          <div class="a2ui-row">
            <span class="a2ui-label">${escapeHTML(label)}</span>
            <span class="log-status status-${escapeHTML(value)}">${escapeHTML(value)}</span>
          </div>
        `;
      } else if (child.component === 'Signature') {
        return `
          <div class="a2ui-row" style="margin-top: 0.5rem; flex-direction: column; align-items: flex-start; gap: 0.25rem;">
            <span class="a2ui-label">${escapeHTML(label)}</span>
            <span class="a2ui-val-mono" style="width: 100%; word-break: break-all;">${escapeHTML(value)}</span>
          </div>
        `;
      }
      return '';
    }).join('');

    outputDisplay.innerHTML = `
      <div class="a2ui-card a2ui-card-${escapeHTML(variant)}">
        <div class="a2ui-header">
          <h3>
            <span class="a2ui-badge-icon">${variant === 'success' ? '✅' : 'ℹ️'}</span>
            ${escapeHTML(title)}
          </h3>
          <p>${escapeHTML(description)}</p>
        </div>
        <div class="a2ui-children">
          ${childrenHTML}
        </div>
      </div>
    `;
  }

  // Render Security Violations / Errors
  function renderError(type, message) {
    const isSecurity = type === 'security_violation';
    outputDisplay.innerHTML = `
      <div class="error-banner ${isSecurity ? 'banner-violation' : 'banner-error'}">
        <h3>
          <span>${isSecurity ? '🚨 Security Policy Blocked' : '⚠️ Execution Error'}</span>
        </h3>
        <p>${escapeHTML(message)}</p>
      </div>
    `;
  }

  function renderConfirmation(message, statement, token) {
    outputDisplay.innerHTML = `
      <div class="error-banner" style="border-left-color: var(--accent-blue); background-color: rgba(61, 133, 198, 0.1);">
        <h3>
          <span>ℹ️ Human Confirmation Required</span>
        </h3>
        <p>${escapeHTML(message)}</p>
        <button id="confirm-hitl-btn" style="margin-top: 15px; padding: 10px 15px; background: var(--accent-blue); border: none; border-radius: 6px; color: white; cursor: pointer; font-family: inherit; font-weight: bold;">
          Confirm Action
        </button>
      </div>
    `;
    document.getElementById('confirm-hitl-btn').addEventListener('click', () => {
      submitLog(statement, token);
    });
  }

  function renderClarification(question) {
    outputDisplay.innerHTML = `
      <div class="error-banner" style="border-left-color: var(--accent-orange); background-color: rgba(245, 166, 35, 0.1);">
        <h3>
          <span>🤔 Clarification Needed</span>
        </h3>
        <p>${escapeHTML(question)}</p>
      </div>
    `;
  }

  // Handle Form Submission
  consoleForm.addEventListener('submit', (e) => {
    e.preventDefault();
    const statement = statementInput.value.trim();
    if (!statement) return;
    submitLog(statement);
  });

  async function submitLog(statement, confirmationToken = null) {
    resetTimeline();
    outputDisplay.innerHTML = '<div class="loading">Orchestrating agent...</div>';
    
    // Disable submit
    const submitBtn = document.getElementById('submit-btn');
    submitBtn.disabled = true;

    try {
      const bodyPayload = { statement };
      if (confirmationToken) {
        bodyPayload.confirmation_token = confirmationToken;
      }

      const response = await fetch('/api/log', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', ...getAuthHeaders() },
        body: JSON.stringify(bodyPayload)
      });
      
      if (!response.ok) throw new Error('API server returned error');
      const data = await response.json();
      
      // Animate trajectory path
      await animatePipeline(data.trajectory, data.status, data.message);

      // Render output card or error message
      if (data.status === 'success' || data.status === 'already_logged') {
        if (data.is_custom_card) {
          renderCustomCard(data.response.layout);
        } else {
          outputDisplay.innerHTML = `
            <div class="a2ui-card">
              <div class="a2ui-header">
                <h3>✅ Intake Logged (Non-High-Stakes)</h3>
                <p>Status: ${escapeHTML(data.response.text || 'Success')}</p>
              </div>
            </div>
          `;
        }
        // Refresh views
        loadLogs();
      } else if (data.status === 'confirmation_required') {
        renderConfirmation(data.message, statement, data.confirmation_token);
      } else if (data.status === 'clarification') {
        renderClarification(data.question);
      } else {
        renderError(data.status, data.message);
      }
    } catch (err) {
      outputDisplay.innerHTML = `<div class="loading" style="color: var(--accent-red)">Orchestration failed: ${escapeHTML(err.message)}</div>`;
    } finally {
      submitBtn.disabled = false;
    }
  }

  // Setup click listeners for demo prompts
  document.querySelectorAll('.input-tips em').forEach(em => {
    em.addEventListener('click', () => {
      statementInput.value = em.textContent.replace(/^"|"$/g, '');
      consoleForm.dispatchEvent(new Event('submit'));
    });
  });

  // Helpers
  function sleep(ms) {
    return new Promise(resolve => setTimeout(resolve, ms));
  }

  function escapeHTML(str) {
    if (!str) return '';
    return str.toString()
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#039;');
  }

  // Initialize auth and load data
  initAuth().then(() => {
    loadSchedule();
    loadLogs();
  });
});
