// Deployed behind a password: an expired session answers 401, so send the browser to the login page.
(() => {
  const nativeFetch = window.fetch.bind(window);
  window.fetch = async (...args) => {
    const response = await nativeFetch(...args);
    if (response.status === 401) window.location.assign("/login");
    return response;
  };
})();
