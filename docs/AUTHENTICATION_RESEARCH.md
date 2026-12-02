# Authentication references for the wizard

**English** · [Deutsch](AUTHENTICATION_RESEARCH.de.md)

Technical reference for the [setup wizard](USER_GUIDE.md). The links document upstream interfaces and guidance. See [compatibility](COMPATIBILITY.md) for live testing evidence.

## Tandoor API settings

The official [Tandoor application router](https://github.com/TandoorRecipes/recipes/blob/develop/vue3/src/apps/tandoor/main.ts) defines parent `/settings` and child `api`. [ApiSettings.vue](https://github.com/TandoorRecipes/recipes/blob/develop/vue3/src/components/settings/ApiSettings.vue) manages access tokens there; [AccessTokenEditor.vue](https://github.com/TandoorRecipes/recipes/blob/develop/vue3/src/components/model_editors/AccessTokenEditor.vue) initializes the scope as `read write`. The wizard therefore derives `<configured public Tandoor origin>/settings/api`; it does not invent a host or accept arbitrary URLs from the user. This targets Tandoor 2-style routing; older/custom deployments may differ. Existing shopping-list API/session behavior still requires real-version compatibility validation.

The token check proves matching account identity and readable shopping lists. There is no write probe, so the UI explicitly avoids claiming write permission has been verified. Users must configure the necessary read/write shopping-list permissions in their Tandoor version. The [official authentication documentation](https://docs.tandoor.dev/features/authentication/) describes other client authentication options; those do not replace this application's existing session-cookie web authentication.

## Bring! social authentication

The official [Bring! further-devices help](https://www.getbring.com/help-center-main-categories/further-devices) says there is no public API and describes using the email in the Bring! profile plus a separately set password for accounts first created with Apple. [Profile/settings help](https://www.getbring.com/help-center-main-categories/profile-settings) describes password changes/recovery and using the same account email across login methods. The [official Apple Watch article](https://www.getbring.com/blog-posts/bring-shopping-list-for-apple-watch) also discusses email access after password setup for Google/Facebook users.

No supported public third-party delegated flow was verified for Google, Apple or Facebook that authorizes this bridge against the correct Bring! account. Bring!'s own social sign-in UI is not evidence that a generic OAuth client may obtain Bring! API access. We therefore implement **no OAuth flow** and perform no provider login, credential interception, cookie capture or browser automation against Bring!/providers. Browser automation in tests only drives the local mocked application.

The UI instead provides three clearly labeled password-setup guides. Each points users to the phone app, their exact Bring! profile email, password settings/recovery and the email/password form. The Apple guide calls out private-relay addresses and mail forwarding. Settings labels differ by app version, so guidance includes the documented alternative locations and official support fallback rather than promising a single universal sequence. Users can continue their usual social login in Bring!; this integration asks only for a separate Bring! password, never a provider password. The unofficial client still remains subject to service/API changes and applicable terms.

German references: [Profil und Einstellungen](https://www.getbring.com/help-center-main-categories/profil-und-einstellungen), [Weitere Geräte](https://www.getbring.com/help-center-main-categories/weitere-gerate). No content or assets from those sites are embedded into the application.
