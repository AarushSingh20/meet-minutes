const msg = document.getElementById("msg");
navigator.mediaDevices
  .getUserMedia({ audio: true })
  .then(async (stream) => {
    stream.getTracks().forEach((t) => t.stop());
    await chrome.storage.local.set({ micGranted: true });
    msg.textContent = "Done! You can close this tab and start recording.";
  })
  .catch(() => {
    msg.textContent = "Permission was denied. Recording will use tab audio only.";
  });

document.getElementById("close").onclick = () => window.close();
