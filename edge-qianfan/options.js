const field = document.getElementById('binding');

async function showBinding() {
  await chrome.storage.local.setAccessLevel({accessLevel: 'TRUSTED_CONTEXTS'});
  let {binding} = await chrome.storage.local.get('binding');
  if (!binding) {
    binding = crypto.randomUUID().replaceAll('-', '');
    await chrome.storage.local.set({binding});
  }
  field.value = binding;
}

field.addEventListener('focus', () => field.select());
showBinding().catch(error => {
  document.getElementById('status').textContent = '无法读取绑定码：' + error.message;
});
