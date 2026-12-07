/* Kohli OTP Mini App — Inbox + Outbox Renderer */

const tg = window.Telegram.WebApp;
tg.expand();
tg.ready();

const API_BASE = window.location.origin; // ya apna domain

async function apiGetMessages(firebaseUrl) {
    const res = await fetch(`${API_BASE}/api/mini/get_messages`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
            init_data: tg.initData,
            firebase_url: firebaseUrl
        })
    });
    return res.json();
}

async function apiGetNumbers(firebaseUrl) {
    const res = await fetch(`${API_BASE}/api/mini/get_numbers`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
            init_data: tg.initData,
            firebase_url: firebaseUrl,
            only_extracted: true
        })
    });
    return res.json();
}

function renderMessages(messages, container) {
    container.innerHTML = '';
    if (!messages.length) {
        container.innerHTML = '<p class="empty">No messages found.</p>';
        return;
    }
    messages.forEach(m => {
        const div = document.createElement('div');
        div.className = `msg-item ${m.type}`;
        div.innerHTML = `
            <div class="msg-head">
                <span class="sender">${m.type === 'incoming' ? '📥 ' + m.sender : '📤 OUT'}</span>
                <span class="number">${m.number}</span>
            </div>
            <div class="msg-body">${m.body || '(no body)'}</div>
            <div class="msg-meta">
                <small>${m.device_id} • ${m.timestamp || 'N/A'}</small>
            </div>
        `;
        container.appendChild(div);
    });
}

async function loadMessages() {
    const container = document.getElementById('msg-list');
    const fbUrl = document.getElementById('firebase-url').value.trim();
    if (!fbUrl) {
        container.innerHTML = '<p class="error">Firebase URL daal bhai!</p>';
        return;
    }
    container.innerHTML = '<p>Loading...</p>';
    try {
        const data = await apiGetMessages(fbUrl);
        if (data.status === 'success') {
            renderMessages(data.messages, container);
        } else {
            container.innerHTML = `<p class="error">${data.detail || 'Error'}</p>`;
        }
    } catch (e) {
        container.innerHTML = `<p class="error">${e.message}</p>`;
    }
}

async function loadNumbers() {
    const container = document.getElementById('msg-list');
    const fbUrl = document.getElementById('firebase-url').value.trim();
    if (!fbUrl) {
        container.innerHTML = '<p class="error">Firebase URL daal bhai!</p>';
        return;
    }
    container.innerHTML = '<p>Loading numbers...</p>';
    try {
        const data = await apiGetNumbers(fbUrl);
        if (data.status === 'success') {
            renderMessages(data.numbers, container);
        } else {
            container.innerHTML = `<p class="error">${data.detail || 'Error'}</p>`;
        }
    } catch (e) {
        container.innerHTML = `<p class="error">${e.message}</p>`;
    }
}

document.getElementById('load-btn')?.addEventListener('click', loadMessages);
document.getElementById('numbers-btn')?.addEventListener('click', loadNumbers);
