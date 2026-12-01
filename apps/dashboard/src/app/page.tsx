const services = [
  { name: "Gateway", url: "http://localhost:8000/health/live" },
  { name: "Control API", url: "http://localhost:8001/health/live" },
  { name: "Prometheus", url: "http://localhost:9090" },
];

export default function Home() {
  return (
    <main className="mx-auto flex min-h-screen max-w-5xl flex-col justify-center px-6 py-16">
      <p className="mb-3 text-sm font-semibold uppercase tracking-[0.2em] text-indigo-600">
        Learning project · Foundation
      </p>
      <h1 className="max-w-3xl text-5xl font-bold tracking-tight text-slate-950">
        BYOK Unified AI Gateway
      </h1>
      <p className="mt-5 max-w-2xl text-lg leading-8 text-slate-600">
        The control plane is ready. F02 will add organizations and users; F03 will add
        gateway creation.
      </p>

      <section className="mt-12 grid gap-4 md:grid-cols-3" aria-label="Local services">
        {services.map((service) => (
          <a
            className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm transition hover:-translate-y-1 hover:border-indigo-300 hover:shadow-md"
            href={service.url}
            key={service.name}
          >
            <span className="text-sm text-slate-500">Service</span>
            <strong className="mt-2 block text-lg text-slate-900">{service.name}</strong>
            <span className="mt-4 block text-sm text-indigo-600">Open →</span>
          </a>
        ))}
      </section>
    </main>
  );
}

