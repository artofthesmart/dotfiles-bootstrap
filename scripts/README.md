# Desktop and compatibility scripts

`setup-local-ai.*` are interactive native desktop wizards, separate from the
shell/tool bootstrap and container profile. They may install/start desktop
applications and Ollama only through their existing approval flow.

`copilot-local.*` are retained compatibility launchers. Launcher/provider
ownership belongs to `copilot-local`; remove or redirect them only after that
repository has a working replacement. Bootstrap never invokes them.
