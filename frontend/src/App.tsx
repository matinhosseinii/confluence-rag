import { useEffect, useState } from 'react';

export default function App() {
  const [status, setStatus] = useState('در حال بررسی ارتباط با سامانه…');

  useEffect(() => {
    let active = true;
    const controller = new AbortController();
    const timeout = window.setTimeout(() => {
      if (active) setStatus('مهلت بررسی ارتباط با سامانه به پایان رسید.');
      controller.abort();
    }, 15000);
    fetch('/api/v1/health', { signal: controller.signal })
      .then(async (response) => {
        const data = await response.json();
        if (!response.ok || data.status !== 'healthy') {
          throw new Error('unhealthy');
        }
        if (active && !controller.signal.aborted) {
          setStatus('سامانه و سرویس‌های وابسته در دسترس هستند.');
        }
      })
      .catch(() => {
        if (active && !controller.signal.aborted) {
          setStatus('ارتباط با سامانه یا یکی از سرویس‌های وابسته برقرار نیست.');
        }
      })
      .finally(() => window.clearTimeout(timeout));
    return () => {
      active = false;
      window.clearTimeout(timeout);
      controller.abort();
    };
  }, []);

  return (
    <main>
      <h1>پایگاه دانش آزمایشی</h1>
      <p>محیط محلی برای مستندات ساختگی فارسی</p>
      <section aria-labelledby="status-title">
        <h2 id="status-title">وضعیت سامانه</h2>
        <p role="status">{status}</p>
      </section>
      <p>این نسخه فقط زیرساخت اولیه را فراهم می‌کند.</p>
    </main>
  );
}
