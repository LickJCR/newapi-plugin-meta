// SPDX-License-Identifier: MIT
package main

import (
	"encoding/json"
	"net/http"
	"strconv"
)

// On standard submissions the stock host writes a TaskError directly. Only
// translate its upstream HTTP wrapper. Local quota, auth and validation errors
// belong to New API and the enhanced route has its own plugin presenter.
func standardSubmit(path string) bool {
	return path == "/v1/videos" || path == "/v1/video/generations" || path == "/v1/tasks/"+pluginKey
}

type publicSubmitError struct {
	Code      string `json:"code"`
	Message   string `json:"message"`
	Type      string `json:"type,omitempty"`
	Retryable bool   `json:"retryable"`
	Data      any    `json:"data"`
}

func translateSubmitError(status int, body []byte) ([]byte, bool) {
	var envelope struct {
		Code    string
		Message string
	}
	if status < 400 || status > 599 || json.Unmarshal(body, &envelope) != nil || envelope.Code != "fail_to_fetch_task" {
		return body, false
	}
	// The HTTP status is authoritative. Never copy vendor text, URLs, headers,
	// freeform error codes or nested response data into the reply.
	detail := ""
	if len(envelope.Message) <= 65536 {
		var d struct {
			Code  string
			Error struct{ Code string }
		}
		if json.Unmarshal([]byte(envelope.Message), &d) == nil {
			detail = d.Error.Code
			if detail == "" {
				detail = d.Code
			}
		}
	}
	e := publicSubmitError{Code: "request_rejected", Message: "Request rejected"}
	switch status {
	case 400, 422:
		e.Code, e.Message = "invalid_request", "Invalid request. Check the parameters and inputs."
		if status == 422 {
			e.Message = "Request validation failed. Check the parameters and inputs."
		}
		switch detail {
		case "invalid_value":
			e.Code, e.Message = detail, "Invalid parameter value"
		case "unsupported_parameter":
			e.Code, e.Message = detail, "Unsupported request parameter"
		case "unsupported_value":
			e.Code, e.Message = detail, "Unsupported parameter value"
		}
	case 401:
		e.Code, e.Message = "authentication_error", "Authentication failed"
		if detail == "invalid_api_key" {
			e.Code, e.Message = detail, "API key authentication failed"
		}
	case 402:
		e.Code, e.Type, e.Message = "billing_not_configured", "billing_error", "Meta 上游计费校验未通过，请联系站点管理员检查 Meta 团队账单。请勿重复提交。"
	case 403:
		e.Code, e.Message = "permission_denied", "Access denied"
	case 404:
		e.Code, e.Message = "not_found", "Resource not found"
		switch detail {
		case "model_not_found":
			e.Code, e.Message = detail, "Model not found or unavailable"
		case "file_not_found":
			e.Code, e.Message = detail, "File not found"
		case "task_not_found":
			e.Code, e.Message = detail, "Task not found"
		}
	case 405:
		e.Code, e.Message = "method_not_allowed", "Method not allowed"
	case 408:
		e.Code, e.Message = "request_timeout", "Request timed out. Check for an existing task before resubmitting."
	case 409:
		e.Code, e.Message = "request_conflict", "Request conflict"
	case 410:
		e.Code, e.Message = "resource_expired", "Resource expired"
	case 413:
		e.Code, e.Message = "payload_too_large", "Request exceeds the allowed size"
	case 415:
		e.Code, e.Message = "unsupported_media_type", "Unsupported media type"
	case 429:
		e.Code, e.Message = "rate_limit_exceeded", "Too many requests"
	case 502:
		e.Code, e.Message = "bad_gateway", "Invalid response from the upstream service"
	case 503:
		e.Code, e.Message = "service_unavailable", "Service temporarily unavailable"
		switch detail {
		case "server_shutting_down":
			e.Code, e.Message = detail, "Service shutting down"
		case "service_overloaded":
			e.Code, e.Message = detail, "Service temporarily overloaded"
		case "backend_unavailable":
			e.Code, e.Message = detail, "Upstream temporarily unavailable"
		}
	case 504:
		e.Code, e.Message = "gateway_timeout", "Gateway timed out. Check for an existing task before resubmitting."
	default:
		if status >= 500 {
			e.Code, e.Message = "server_error", "Upstream service error"
		}
	}
	if status == 400 || status == 403 || status == 422 {
		switch detail {
		case "content_policy_violation":
			e.Code, e.Message = detail, "Video blocked by content policy"
		case "user_blocked":
			e.Code, e.Message = detail, "Request blocked for this user"
		}
	}
	switch status {
	case 408, 429, 500, 502, 503, 504:
		e.Retryable = true
	}
	out, _ := json.Marshal(e)
	return out, true
}

func setBodyLength(resp *http.Response, size int) {
	resp.ContentLength = int64(size)
	resp.Header.Set("Content-Length", strconv.Itoa(size))
	resp.Header.Del("ETag")
	resp.Header.Set("Cache-Control", "private, no-store")
}
