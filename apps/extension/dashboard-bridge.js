function dashboardUserId(){return localStorage.getItem('nextrole-user-id')||'demo-user'}
function dashboardToken(){return localStorage.getItem('nextrole-auth-token')||null}
function publishDashboardUser(){chrome.runtime.sendMessage({type:'SYNC_DASHBOARD_USER',userId:dashboardUserId(),token:dashboardToken()}).catch(()=>{})}
chrome.runtime.onMessage.addListener((message,_sender,sendResponse)=>{if(message.type==='GET_DASHBOARD_USER'){sendResponse({userId:dashboardUserId(),token:dashboardToken()});return true}})
publishDashboardUser()
window.addEventListener('storage',publishDashboardUser)
window.addEventListener('nextrole-user-changed',publishDashboardUser)
