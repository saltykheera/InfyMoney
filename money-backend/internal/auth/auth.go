package auth

import (
	"context"
	"crypto/subtle"
	"net/http"
	"os"
	"strings"
)

type ctxKey string

const (
	userIDKey    ctxKey = "auth_user_id"
	actorTypeKey ctxKey = "auth_actor_type"
	traceIDKey   ctxKey = "trace_id"
)

const (
	DefaultDevToken  = "dev-paisa-token"
	DefaultDevUserID = "default"
)

// Authenticator maps bearer API keys to trusted user_id values.
// Never trusts user_id from raw request payloads.
type Authenticator struct {
	tokens   map[string]string // token -> user_id
	disabled bool
}

// NewFromEnv builds an Authenticator from env vars:
//   - MONEY_API_KEYS: comma-separated "token:user_id" pairs (or bare token -> "default")
//   - MONEY_API_KEY: single token -> "default"
//   - MONEY_AUTH_DISABLED=true: allow unauthenticated requests as "default" (dev only)
//
// If none are set, defaults to dev-paisa-token -> "default" so local setup works safely.
func NewFromEnv() *Authenticator {
	if strings.EqualFold(os.Getenv("MONEY_AUTH_DISABLED"), "true") {
		return &Authenticator{disabled: true, tokens: map[string]string{}}
	}
	tokens := map[string]string{}
	if pairs := strings.TrimSpace(os.Getenv("MONEY_API_KEYS")); pairs != "" {
		for _, pair := range strings.Split(pairs, ",") {
			pair = strings.TrimSpace(pair)
			if pair == "" {
				continue
			}
			parts := strings.SplitN(pair, ":", 2)
			if len(parts) == 2 {
				tokens[strings.TrimSpace(parts[0])] = strings.TrimSpace(parts[1])
			} else {
				tokens[parts[0]] = DefaultDevUserID
			}
		}
	}
	if single := strings.TrimSpace(os.Getenv("MONEY_API_KEY")); single != "" {
		tokens[single] = DefaultDevUserID
	}
	if len(tokens) == 0 {
		tokens[DefaultDevToken] = DefaultDevUserID
	}
	return &Authenticator{tokens: tokens}
}

// NewStatic constructs an Authenticator with an explicit token -> user_id map.
func NewStatic(tokens map[string]string) *Authenticator {
	copied := make(map[string]string, len(tokens))
	for k, v := range tokens {
		copied[k] = v
	}
	return &Authenticator{tokens: copied}
}

// Verify checks a bearer token string and returns the mapped user_id.
func (a *Authenticator) Verify(rawToken string) (string, bool) {
	if a.disabled {
		return DefaultDevUserID, true
	}
	rawToken = strings.TrimSpace(rawToken)
	if rawToken == "" {
		return "", false
	}
	for tok, uid := range a.tokens {
		if subtle.ConstantTimeCompare([]byte(rawToken), []byte(tok)) == 1 {
			return uid, true
		}
	}
	return "", false
}

// ExtractBearer extracts a Bearer token from an Authorization header.
func ExtractBearer(authHeader string) string {
	parts := strings.SplitN(strings.TrimSpace(authHeader), " ", 2)
	if len(parts) != 2 || !strings.EqualFold(parts[0], "bearer") {
		return ""
	}
	return strings.TrimSpace(parts[1])
}

func WithUserID(ctx context.Context, userID string) context.Context {
	return context.WithValue(ctx, userIDKey, userID)
}

func UserID(ctx context.Context) string {
	if v, ok := ctx.Value(userIDKey).(string); ok && v != "" {
		return v
	}
	return DefaultDevUserID
}

func WithActorType(ctx context.Context, actorType string) context.Context {
	return context.WithValue(ctx, actorTypeKey, actorType)
}

func ActorType(ctx context.Context) string {
	if v, ok := ctx.Value(actorTypeKey).(string); ok && v != "" {
		return v
	}
	return "USER"
}

func WithTraceID(ctx context.Context, traceID string) context.Context {
	return context.WithValue(ctx, traceIDKey, traceID)
}

func TraceID(ctx context.Context) string {
	if v, ok := ctx.Value(traceIDKey).(string); ok && v != "" {
		return v
	}
	return ""
}

// Middleware enforces Bearer token auth unless disabled.
func (a *Authenticator) Middleware(next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if a.disabled {
			ctx := WithUserID(r.Context(), DefaultDevUserID)
			next.ServeHTTP(w, r.WithContext(ctx))
			return
		}
		tok := ExtractBearer(r.Header.Get("Authorization"))
		uid, ok := a.Verify(tok)
		if !ok {
			w.Header().Set("Content-Type", "application/json")
			w.WriteHeader(http.StatusUnauthorized)
			_, _ = w.Write([]byte(`{"error":{"code":"UNAUTHORIZED","message":"missing or invalid bearer token"}}`))
			return
		}
		ctx := WithUserID(r.Context(), uid)
		next.ServeHTTP(w, r.WithContext(ctx))
	})
}
