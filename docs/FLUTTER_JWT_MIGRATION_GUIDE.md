# Flutter JWT Authentication Migration Guide

**Target Audience**: Flutter Frontend Team  
**Migration**: HTTP Basic Auth → JWT Bearer Tokens  
**Date**: December 15, 2025  
**API Base URL**: `http://your-api-server:8000`

---

## 📋 Table of Contents

1. [Overview](#overview)
2. [What Changed](#what-changed)
3. [Required Packages](#required-packages)
4. [Token Storage Strategy](#token-storage-strategy)
5. [Authentication Service Implementation](#authentication-service-implementation)
6. [API Client with Interceptors](#api-client-with-interceptors)
7. [Login Flow](#login-flow)
8. [Protected API Calls](#protected-api-calls)
9. [Token Refresh Implementation](#token-refresh-implementation)
10. [Logout Implementation](#logout-implementation)
11. [Error Handling](#error-handling)
12. [State Management Integration](#state-management-integration)
13. [Complete Code Examples](#complete-code-examples)
14. [Testing Checklist](#testing-checklist)
15. [Common Issues & Solutions](#common-issues--solutions)

---

## 🎯 Overview

The CAMS backend has migrated from HTTP Basic Authentication to JWT (JSON Web Token) authentication. This provides better security, stateless authentication, and improved mobile app experience with token refresh capabilities.

### Key Changes:
- **Authentication Method**: Basic Auth → JWT Bearer Tokens
- **Token Lifecycle**: Access tokens (15 min) + Refresh tokens (7 days)
- **Storage**: Secure token storage required
- **API Calls**: Authorization header format changed

---

## 🔄 What Changed

### Before (HTTP Basic Auth)

```dart
// ❌ OLD WAY - Don't use anymore
final response = await http.get(
  Uri.parse('$baseUrl/auth/me'),
  headers: {
    'Authorization': 'Basic ${base64Encode(utf8.encode('$email:$password'))}',
  },
);
```

**Problems**:
- ❌ Credentials sent with every request
- ❌ Password stored in memory
- ❌ No token expiration
- ❌ Not mobile-friendly

---

### After (JWT Bearer Token)

```dart
// ✅ NEW WAY - Use this
final response = await http.get(
  Uri.parse('$baseUrl/auth/me'),
  headers: {
    'Authorization': 'Bearer $accessToken',
  },
);
```

**Benefits**:
- ✅ Tokens instead of credentials
- ✅ Automatic expiration (15 min)
- ✅ Refresh token for seamless UX
- ✅ Stateless and scalable
- ✅ Mobile-friendly pattern

---

## 📦 Required Packages

Add these to your `pubspec.yaml`:

```yaml
dependencies:
  flutter:
    sdk: flutter
  
  # HTTP Client
  http: ^1.1.0
  dio: ^5.4.0  # Alternative to http (recommended for interceptors)
  
  # Secure Storage
  flutter_secure_storage: ^9.0.0
  
  # State Management (choose one)
  provider: ^6.1.1
  riverpod: ^2.4.9
  bloc: ^8.1.3
  
  # Optional but recommended
  jwt_decoder: ^2.0.1  # For decoding JWT tokens locally
  connectivity_plus: ^5.0.2  # Check network before refresh
```

Install packages:
```bash
flutter pub get
```

---

## 🔐 Token Storage Strategy

### ⚠️ Security Best Practices

**DO**:
- ✅ Use `flutter_secure_storage` for tokens
- ✅ Store tokens encrypted
- ✅ Clear tokens on logout
- ✅ Validate token expiry before use

**DON'T**:
- ❌ Store tokens in SharedPreferences (not secure)
- ❌ Store passwords (never!)
- ❌ Expose tokens in logs
- ❌ Store tokens as plain text files

---

### Token Storage Implementation

Create `lib/services/token_storage.dart`:

```dart
import 'package:flutter_secure_storage/flutter_secure_storage.dart';

class TokenStorage {
  static const _storage = FlutterSecureStorage();
  
  // Storage keys
  static const _accessTokenKey = 'access_token';
  static const _refreshTokenKey = 'refresh_token';
  static const _tokenTypeKey = 'token_type';
  
  // Save tokens after login
  Future<void> saveTokens({
    required String accessToken,
    required String refreshToken,
    String tokenType = 'bearer',
  }) async {
    await Future.wait([
      _storage.write(key: _accessTokenKey, value: accessToken),
      _storage.write(key: _refreshTokenKey, value: refreshToken),
      _storage.write(key: _tokenTypeKey, value: tokenType),
    ]);
  }
  
  // Get access token
  Future<String?> getAccessToken() async {
    return await _storage.read(key: _accessTokenKey);
  }
  
  // Get refresh token
  Future<String?> getRefreshToken() async {
    return await _storage.read(key: _refreshTokenKey);
  }
  
  // Check if user is logged in
  Future<bool> hasValidTokens() async {
    final accessToken = await getAccessToken();
    final refreshToken = await getRefreshToken();
    return accessToken != null && refreshToken != null;
  }
  
  // Clear all tokens (logout)
  Future<void> clearTokens() async {
    await Future.wait([
      _storage.delete(key: _accessTokenKey),
      _storage.delete(key: _refreshTokenKey),
      _storage.delete(key: _tokenTypeKey),
    ]);
  }
  
  // Update only access token (after refresh)
  Future<void> updateAccessToken(String accessToken) async {
    await _storage.write(key: _accessTokenKey, value: accessToken);
  }
}
```

---

## 🔑 Authentication Service Implementation

Create `lib/services/auth_service.dart`:

```dart
import 'dart:convert';
import 'package:http/http.dart' as http;
import 'token_storage.dart';

class AuthService {
  final String baseUrl;
  final TokenStorage _tokenStorage = TokenStorage();
  
  AuthService({required this.baseUrl});
  
  // Login - Returns tokens
  Future<LoginResult> login({
    required String email,
    required String password,
  }) async {
    try {
      final response = await http.post(
        Uri.parse('$baseUrl/auth/login'),
        headers: {'Content-Type': 'application/json'},
        body: jsonEncode({
          'email': email,
          'password': password,
        }),
      );
      
      if (response.statusCode == 200) {
        final data = jsonDecode(response.body);
        
        // Save tokens securely
        await _tokenStorage.saveTokens(
          accessToken: data['access_token'],
          refreshToken: data['refresh_token'],
          tokenType: data['token_type'] ?? 'bearer',
        );
        
        return LoginResult.success();
      } else if (response.statusCode == 401) {
        final error = jsonDecode(response.body);
        return LoginResult.failure(
          error['detail'] ?? 'Invalid email or password',
        );
      } else {
        return LoginResult.failure('Login failed. Please try again.');
      }
    } catch (e) {
      return LoginResult.failure('Network error: ${e.toString()}');
    }
  }
  
  // Register new student
  Future<RegisterResult> registerStudent({
    required String email,
    required String password,
    required String name,
    required String studentId,
    required String department,
    required int year,
    required String phone,
  }) async {
    try {
      final response = await http.post(
        Uri.parse('$baseUrl/auth/register'),
        headers: {'Content-Type': 'application/json'},
        body: jsonEncode({
          'email': email,
          'password': password,
          'name': name,
          'student_id': studentId,
          'department': department,
          'year': year,
          'phone': phone,
        }),
      );
      
      if (response.statusCode == 201) {
        final data = jsonDecode(response.body);
        return RegisterResult.success(data['message']);
      } else {
        final error = jsonDecode(response.body);
        return RegisterResult.failure(
          error['detail'] ?? 'Registration failed',
        );
      }
    } catch (e) {
      return RegisterResult.failure('Network error: ${e.toString()}');
    }
  }
  
  // Refresh access token
  Future<bool> refreshAccessToken() async {
    try {
      final refreshToken = await _tokenStorage.getRefreshToken();
      
      if (refreshToken == null) {
        return false;
      }
      
      final response = await http.post(
        Uri.parse('$baseUrl/auth/refresh'),
        headers: {'Content-Type': 'application/json'},
        body: jsonEncode({
          'refresh_token': refreshToken,
        }),
      );
      
      if (response.statusCode == 200) {
        final data = jsonDecode(response.body);
        
        // Update access token (keep refresh token)
        await _tokenStorage.updateAccessToken(data['access_token']);
        
        return true;
      } else {
        // Refresh token invalid or expired - user must login again
        await _tokenStorage.clearTokens();
        return false;
      }
    } catch (e) {
      print('Token refresh error: $e');
      return false;
    }
  }
  
  // Logout - Clear tokens
  Future<void> logout() async {
    await _tokenStorage.clearTokens();
  }
  
  // Check if user is authenticated
  Future<bool> isAuthenticated() async {
    return await _tokenStorage.hasValidTokens();
  }
}

// Result classes for type-safe responses
class LoginResult {
  final bool success;
  final String? errorMessage;
  
  LoginResult.success() : success = true, errorMessage = null;
  LoginResult.failure(this.errorMessage) : success = false;
}

class RegisterResult {
  final bool success;
  final String message;
  
  RegisterResult.success(this.message) : success = true;
  RegisterResult.failure(this.message) : success = false;
}
```

---

## 🌐 API Client with Interceptors

### Option 1: Using Dio (Recommended)

Create `lib/services/api_client.dart`:

```dart
import 'package:dio/dio.dart';
import 'token_storage.dart';
import 'auth_service.dart';

class ApiClient {
  final Dio _dio;
  final TokenStorage _tokenStorage = TokenStorage();
  final AuthService _authService;
  
  ApiClient({
    required String baseUrl,
    required AuthService authService,
  }) : _authService = authService,
       _dio = Dio(BaseOptions(
         baseUrl: baseUrl,
         connectTimeout: const Duration(seconds: 30),
         receiveTimeout: const Duration(seconds: 30),
         headers: {
           'Content-Type': 'application/json',
         },
       )) {
    _setupInterceptors();
  }
  
  void _setupInterceptors() {
    _dio.interceptors.add(
      InterceptorsWrapper(
        // Add Authorization header to every request
        onRequest: (options, handler) async {
          final accessToken = await _tokenStorage.getAccessToken();
          
          if (accessToken != null) {
            options.headers['Authorization'] = 'Bearer $accessToken';
          }
          
          return handler.next(options);
        },
        
        // Handle 401 errors (token expired)
        onError: (error, handler) async {
          if (error.response?.statusCode == 401) {
            // Token expired - try to refresh
            final refreshed = await _authService.refreshAccessToken();
            
            if (refreshed) {
              // Retry the original request with new token
              final options = error.requestOptions;
              final accessToken = await _tokenStorage.getAccessToken();
              options.headers['Authorization'] = 'Bearer $accessToken';
              
              try {
                final response = await _dio.fetch(options);
                return handler.resolve(response);
              } catch (e) {
                return handler.reject(error);
              }
            } else {
              // Refresh failed - user must login again
              // Navigate to login screen (implement in your app)
              return handler.reject(error);
            }
          }
          
          return handler.next(error);
        },
      ),
    );
  }
  
  // GET request
  Future<Response> get(String path, {Map<String, dynamic>? queryParameters}) {
    return _dio.get(path, queryParameters: queryParameters);
  }
  
  // POST request
  Future<Response> post(String path, {dynamic data}) {
    return _dio.post(path, data: data);
  }
  
  // PATCH request
  Future<Response> patch(String path, {dynamic data}) {
    return _dio.patch(path, data: data);
  }
  
  // DELETE request
  Future<Response> delete(String path) {
    return _dio.delete(path);
  }
}
```

---

### Option 2: Using http Package

Create `lib/services/http_client.dart`:

```dart
import 'dart:convert';
import 'package:http/http.dart' as http;
import 'token_storage.dart';
import 'auth_service.dart';

class HttpClient {
  final String baseUrl;
  final TokenStorage _tokenStorage = TokenStorage();
  final AuthService _authService;
  
  HttpClient({
    required this.baseUrl,
    required AuthService authService,
  }) : _authService = authService;
  
  // Get headers with Authorization token
  Future<Map<String, String>> _getHeaders() async {
    final accessToken = await _tokenStorage.getAccessToken();
    
    return {
      'Content-Type': 'application/json',
      if (accessToken != null) 'Authorization': 'Bearer $accessToken',
    };
  }
  
  // GET request with auto-refresh
  Future<http.Response> get(String path) async {
    final uri = Uri.parse('$baseUrl$path');
    final headers = await _getHeaders();
    
    var response = await http.get(uri, headers: headers);
    
    // If 401, try refreshing token and retry
    if (response.statusCode == 401) {
      final refreshed = await _authService.refreshAccessToken();
      
      if (refreshed) {
        // Retry with new token
        final newHeaders = await _getHeaders();
        response = await http.get(uri, headers: newHeaders);
      }
    }
    
    return response;
  }
  
  // POST request with auto-refresh
  Future<http.Response> post(String path, {Map<String, dynamic>? body}) async {
    final uri = Uri.parse('$baseUrl$path');
    final headers = await _getHeaders();
    
    var response = await http.post(
      uri,
      headers: headers,
      body: body != null ? jsonEncode(body) : null,
    );
    
    // If 401, try refreshing token and retry
    if (response.statusCode == 401) {
      final refreshed = await _authService.refreshAccessToken();
      
      if (refreshed) {
        final newHeaders = await _getHeaders();
        response = await http.post(
          uri,
          headers: newHeaders,
          body: body != null ? jsonEncode(body) : null,
        );
      }
    }
    
    return response;
  }
  
  // PATCH request
  Future<http.Response> patch(String path, {Map<String, dynamic>? body}) async {
    final uri = Uri.parse('$baseUrl$path');
    final headers = await _getHeaders();
    
    var response = await http.patch(
      uri,
      headers: headers,
      body: body != null ? jsonEncode(body) : null,
    );
    
    if (response.statusCode == 401) {
      final refreshed = await _authService.refreshAccessToken();
      
      if (refreshed) {
        final newHeaders = await _getHeaders();
        response = await http.patch(
          uri,
          headers: newHeaders,
          body: body != null ? jsonEncode(body) : null,
        );
      }
    }
    
    return response;
  }
  
  // DELETE request
  Future<http.Response> delete(String path) async {
    final uri = Uri.parse('$baseUrl$path');
    final headers = await _getHeaders();
    
    var response = await http.delete(uri, headers: headers);
    
    if (response.statusCode == 401) {
      final refreshed = await _authService.refreshAccessToken();
      
      if (refreshed) {
        final newHeaders = await _getHeaders();
        response = await http.delete(uri, headers: newHeaders);
      }
    }
    
    return response;
  }
}
```

---

## 🔐 Login Flow

### Login Screen Example

```dart
import 'package:flutter/material.dart';
import '../services/auth_service.dart';

class LoginScreen extends StatefulWidget {
  const LoginScreen({Key? key}) : super(key: key);
  
  @override
  State<LoginScreen> createState() => _LoginScreenState();
}

class _LoginScreenState extends State<LoginScreen> {
  final _formKey = GlobalKey<FormState>();
  final _emailController = TextEditingController();
  final _passwordController = TextEditingController();
  bool _isLoading = false;
  
  final AuthService _authService = AuthService(
    baseUrl: 'http://your-api-server:8000',
  );
  
  Future<void> _handleLogin() async {
    if (!_formKey.currentState!.validate()) {
      return;
    }
    
    setState(() => _isLoading = true);
    
    try {
      final result = await _authService.login(
        email: _emailController.text.trim(),
        password: _passwordController.text,
      );
      
      if (result.success) {
        // Login successful - Navigate to home
        if (mounted) {
          Navigator.pushReplacementNamed(context, '/home');
        }
      } else {
        // Show error message
        if (mounted) {
          ScaffoldMessenger.of(context).showSnackBar(
            SnackBar(
              content: Text(result.errorMessage ?? 'Login failed'),
              backgroundColor: Colors.red,
            ),
          );
        }
      }
    } finally {
      if (mounted) {
        setState(() => _isLoading = false);
      }
    }
  }
  
  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(title: const Text('Login')),
      body: Padding(
        padding: const EdgeInsets.all(16.0),
        child: Form(
          key: _formKey,
          child: Column(
            mainAxisAlignment: MainAxisAlignment.center,
            children: [
              TextFormField(
                controller: _emailController,
                decoration: const InputDecoration(
                  labelText: 'Email',
                  border: OutlineInputBorder(),
                ),
                keyboardType: TextInputType.emailAddress,
                validator: (value) {
                  if (value == null || value.isEmpty) {
                    return 'Please enter your email';
                  }
                  return null;
                },
              ),
              const SizedBox(height: 16),
              TextFormField(
                controller: _passwordController,
                decoration: const InputDecoration(
                  labelText: 'Password',
                  border: OutlineInputBorder(),
                ),
                obscureText: true,
                validator: (value) {
                  if (value == null || value.isEmpty) {
                    return 'Please enter your password';
                  }
                  return null;
                },
              ),
              const SizedBox(height: 24),
              SizedBox(
                width: double.infinity,
                child: ElevatedButton(
                  onPressed: _isLoading ? null : _handleLogin,
                  child: _isLoading
                      ? const CircularProgressIndicator()
                      : const Text('Login'),
                ),
              ),
              TextButton(
                onPressed: () {
                  Navigator.pushNamed(context, '/register');
                },
                child: const Text('Don\'t have an account? Register'),
              ),
            ],
          ),
        ),
      ),
    );
  }
  
  @override
  void dispose() {
    _emailController.dispose();
    _passwordController.dispose();
    super.dispose();
  }
}
```

---

## 🌐 Protected API Calls

### Example: Fetch User Profile

```dart
import '../services/api_client.dart';

class UserRepository {
  final ApiClient _apiClient;
  
  UserRepository(this._apiClient);
  
  // Get current user profile
  Future<UserProfile?> getMe() async {
    try {
      final response = await _apiClient.get('/auth/me');
      
      if (response.statusCode == 200) {
        return UserProfile.fromJson(response.data);
      }
      
      return null;
    } catch (e) {
      print('Error fetching user profile: $e');
      return null;
    }
  }
  
  // Get user registrations
  Future<List<Registration>> getMyRegistrations() async {
    try {
      final response = await _apiClient.get('/me/registrations');
      
      if (response.statusCode == 200) {
        final List data = response.data;
        return data.map((json) => Registration.fromJson(json)).toList();
      }
      
      return [];
    } catch (e) {
      print('Error fetching registrations: $e');
      return [];
    }
  }
}

// Model classes
class UserProfile {
  final String id;
  final String email;
  final String name;
  final String userType;
  final bool isActive;
  final StudentProfile? studentProfile;
  final List<OrgRole> organizationRoles;
  
  UserProfile({
    required this.id,
    required this.email,
    required this.name,
    required this.userType,
    required this.isActive,
    this.studentProfile,
    this.organizationRoles = const [],
  });
  
  factory UserProfile.fromJson(Map<String, dynamic> json) {
    return UserProfile(
      id: json['user']['id'],
      email: json['user']['email'],
      name: json['user']['name'],
      userType: json['user']['user_type'],
      isActive: json['user']['is_active'],
      studentProfile: json['student_profile'] != null
          ? StudentProfile.fromJson(json['student_profile'])
          : null,
      organizationRoles: (json['organization_roles'] as List?)
          ?.map((role) => OrgRole.fromJson(role))
          .toList() ?? [],
    );
  }
}

class StudentProfile {
  final int id;
  final String studentId;
  final String department;
  final int year;
  
  StudentProfile({
    required this.id,
    required this.studentId,
    required this.department,
    required this.year,
  });
  
  factory StudentProfile.fromJson(Map<String, dynamic> json) {
    return StudentProfile(
      id: json['id'],
      studentId: json['student_id'],
      department: json['department'],
      year: json['year'],
    );
  }
}

class OrgRole {
  final int orgId;
  final String orgName;
  final String role;
  
  OrgRole({
    required this.orgId,
    required this.orgName,
    required this.role,
  });
  
  factory OrgRole.fromJson(Map<String, dynamic> json) {
    return OrgRole(
      orgId: json['org_id'],
      orgName: json['org_name'],
      role: json['role'],
    );
  }
}

class Registration {
  final int id;
  final int activityId;
  final String activityName;
  final String status;
  
  Registration({
    required this.id,
    required this.activityId,
    required this.activityName,
    required this.status,
  });
  
  factory Registration.fromJson(Map<String, dynamic> json) {
    return Registration(
      id: json['id'],
      activityId: json['activity_id'],
      activityName: json['activity_name'],
      status: json['status'],
    );
  }
}
```

---

## 🔄 Token Refresh Implementation

### Automatic Token Refresh

The interceptor in `ApiClient` automatically handles token refresh:

1. **Request with expired token** → Receives 401
2. **Interceptor catches 401** → Calls refresh endpoint
3. **Gets new access token** → Updates storage
4. **Retries original request** → With new token

### Manual Token Refresh

```dart
// Check if token needs refresh before important operation
Future<void> ensureValidToken() async {
  final authService = AuthService(baseUrl: 'http://your-api-server:8000');
  
  // Optional: Check token expiry locally using jwt_decoder
  final accessToken = await TokenStorage().getAccessToken();
  
  if (accessToken != null) {
    try {
      final decodedToken = JwtDecoder.decode(accessToken);
      final expiryDate = DateTime.fromMillisecondsSinceEpoch(
        decodedToken['exp'] * 1000,
      );
      
      // Refresh if token expires in less than 1 minute
      if (expiryDate.difference(DateTime.now()).inMinutes < 1) {
        await authService.refreshAccessToken();
      }
    } catch (e) {
      // Token invalid - refresh anyway
      await authService.refreshAccessToken();
    }
  }
}
```

---

## 🚪 Logout Implementation

```dart
// Logout button handler
Future<void> handleLogout(BuildContext context) async {
  final authService = AuthService(baseUrl: 'http://your-api-server:8000');
  
  // Clear tokens from secure storage
  await authService.logout();
  
  // Navigate to login screen
  if (context.mounted) {
    Navigator.pushNamedAndRemoveUntil(
      context,
      '/login',
      (route) => false, // Remove all previous routes
    );
  }
}
```

---

## ⚠️ Error Handling

### API Error Response Model

```dart
class ApiError {
  final int statusCode;
  final String message;
  final String? detail;
  
  ApiError({
    required this.statusCode,
    required this.message,
    this.detail,
  });
  
  factory ApiError.fromResponse(Response response) {
    final data = response.data;
    
    if (data is Map<String, dynamic>) {
      return ApiError(
        statusCode: response.statusCode ?? 500,
        message: data['detail'] ?? 'An error occurred',
        detail: data['detail'],
      );
    }
    
    return ApiError(
      statusCode: response.statusCode ?? 500,
      message: 'An error occurred',
    );
  }
}
```

### Error Handling Example

```dart
Future<void> registerForActivity(int activityId) async {
  try {
    final response = await apiClient.post(
      '/activities/$activityId/register',
    );
    
    if (response.statusCode == 201) {
      // Success
      showSuccessMessage('Registration successful!');
    }
  } on DioException catch (e) {
    if (e.response != null) {
      final error = ApiError.fromResponse(e.response!);
      
      switch (error.statusCode) {
        case 401:
          // Unauthorized - session expired
          navigateToLogin();
          showErrorMessage('Session expired. Please login again.');
          break;
        case 403:
          // Forbidden
          showErrorMessage('You don\'t have permission for this action.');
          break;
        case 409:
          // Conflict (already registered, etc.)
          showErrorMessage(error.message);
          break;
        case 422:
          // Validation error
          showErrorMessage(error.message);
          break;
        default:
          showErrorMessage('An error occurred. Please try again.');
      }
    } else {
      // Network error
      showErrorMessage('Network error. Please check your connection.');
    }
  }
}
```

---

## 🎯 State Management Integration

### Using Provider

```dart
import 'package:flutter/material.dart';
import 'package:provider/provider.dart';
import '../services/auth_service.dart';
import '../services/api_client.dart';

class AuthProvider extends ChangeNotifier {
  final AuthService _authService;
  bool _isAuthenticated = false;
  bool _isLoading = true;
  UserProfile? _currentUser;
  
  AuthProvider(this._authService) {
    _checkAuthentication();
  }
  
  bool get isAuthenticated => _isAuthenticated;
  bool get isLoading => _isLoading;
  UserProfile? get currentUser => _currentUser;
  
  Future<void> _checkAuthentication() async {
    _isLoading = true;
    notifyListeners();
    
    _isAuthenticated = await _authService.isAuthenticated();
    
    if (_isAuthenticated) {
      await _loadUserProfile();
    }
    
    _isLoading = false;
    notifyListeners();
  }
  
  Future<void> _loadUserProfile() async {
    // Load user profile from API
    try {
      final apiClient = ApiClient(
        baseUrl: 'http://your-api-server:8000',
        authService: _authService,
      );
      
      final response = await apiClient.get('/auth/me');
      
      if (response.statusCode == 200) {
        _currentUser = UserProfile.fromJson(response.data);
      }
    } catch (e) {
      print('Error loading user profile: $e');
    }
  }
  
  Future<bool> login(String email, String password) async {
    final result = await _authService.login(
      email: email,
      password: password,
    );
    
    if (result.success) {
      _isAuthenticated = true;
      await _loadUserProfile();
      notifyListeners();
      return true;
    }
    
    return false;
  }
  
  Future<void> logout() async {
    await _authService.logout();
    _isAuthenticated = false;
    _currentUser = null;
    notifyListeners();
  }
}

// In main.dart
void main() {
  runApp(
    MultiProvider(
      providers: [
        ChangeNotifierProvider(
          create: (_) => AuthProvider(
            AuthService(baseUrl: 'http://your-api-server:8000'),
          ),
        ),
      ],
      child: const MyApp(),
    ),
  );
}
```

---

## 📝 Complete Code Examples

### Example: Activity Registration Flow

```dart
import 'package:flutter/material.dart';
import '../services/api_client.dart';

class ActivityDetailScreen extends StatelessWidget {
  final int activityId;
  final ApiClient apiClient;
  
  const ActivityDetailScreen({
    Key? key,
    required this.activityId,
    required this.apiClient,
  }) : super(key: key);
  
  Future<void> _registerForActivity(BuildContext context) async {
    try {
      // Show loading
      showDialog(
        context: context,
        barrierDismissible: false,
        builder: (context) => const Center(
          child: CircularProgressIndicator(),
        ),
      );
      
      // Make API call
      final response = await apiClient.post(
        '/activities/$activityId/register',
      );
      
      // Hide loading
      if (context.mounted) {
        Navigator.pop(context);
      }
      
      if (response.statusCode == 201) {
        // Success
        if (context.mounted) {
          ScaffoldMessenger.of(context).showSnackBar(
            const SnackBar(
              content: Text('Successfully registered for activity!'),
              backgroundColor: Colors.green,
            ),
          );
          
          // Refresh activity details
          Navigator.pop(context); // Return to list
        }
      }
    } catch (e) {
      // Hide loading
      if (context.mounted) {
        Navigator.pop(context);
        
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(
            content: Text('Registration failed: ${e.toString()}'),
            backgroundColor: Colors.red,
          ),
        );
      }
    }
  }
  
  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(title: const Text('Activity Details')),
      body: Column(
        children: [
          // Activity details here
          const Spacer(),
          Padding(
            padding: const EdgeInsets.all(16.0),
            child: SizedBox(
              width: double.infinity,
              child: ElevatedButton(
                onPressed: () => _registerForActivity(context),
                child: const Text('Register for Activity'),
              ),
            ),
          ),
        ],
      ),
    );
  }
}
```

---

## ✅ Testing Checklist

### Unit Tests

```dart
import 'package:flutter_test/flutter_test.dart';
import '../lib/services/auth_service.dart';

void main() {
  group('AuthService Tests', () {
    test('Login with valid credentials should succeed', () async {
      final authService = AuthService(
        baseUrl: 'http://localhost:8000',
      );
      
      final result = await authService.login(
        email: 'test@university.edu',
        password: 'TestPass123',
      );
      
      expect(result.success, true);
    });
    
    test('Login with invalid credentials should fail', () async {
      final authService = AuthService(
        baseUrl: 'http://localhost:8000',
      );
      
      final result = await authService.login(
        email: 'test@university.edu',
        password: 'WrongPassword',
      );
      
      expect(result.success, false);
      expect(result.errorMessage, isNotNull);
    });
    
    test('Token refresh should update access token', () async {
      final authService = AuthService(
        baseUrl: 'http://localhost:8000',
      );
      
      // Login first
      await authService.login(
        email: 'test@university.edu',
        password: 'TestPass123',
      );
      
      // Refresh token
      final refreshed = await authService.refreshAccessToken();
      
      expect(refreshed, true);
    });
  });
}
```

### Manual Testing Checklist

#### Authentication Flow
- [ ] User can register new account
- [ ] User can login with valid credentials
- [ ] Invalid credentials show error message
- [ ] Login saves tokens to secure storage
- [ ] User stays logged in after app restart

#### Token Management
- [ ] Access token is sent with API requests
- [ ] Expired access token triggers automatic refresh
- [ ] Refresh token generates new access token
- [ ] Invalid refresh token forces re-login
- [ ] Logout clears all tokens

#### API Calls
- [ ] Protected endpoints work with JWT
- [ ] 401 errors trigger token refresh
- [ ] Refreshed requests succeed
- [ ] Network errors handled gracefully
- [ ] Loading states work correctly

#### Edge Cases
- [ ] App works offline (cached data)
- [ ] App handles network interruptions
- [ ] Token expiry during API call
- [ ] Multiple simultaneous API calls
- [ ] Logout during pending request

---

## 🐛 Common Issues & Solutions

### Issue 1: "401 Unauthorized" on every request

**Cause**: Token not being sent or incorrect format

**Solution**:
```dart
// Check token is saved
final token = await TokenStorage().getAccessToken();
print('Access Token: $token');

// Verify header format (must be "Bearer <token>")
headers: {
  'Authorization': 'Bearer $accessToken',  // ✅ Correct
  // 'Authorization': 'Basic ...',  // ❌ Wrong
}
```

---

### Issue 2: Token refresh loop

**Cause**: Refresh token expired, but app keeps trying to refresh

**Solution**:
```dart
// In refresh method, handle expired refresh token
if (response.statusCode == 401) {
  // Refresh token invalid - clear tokens and logout
  await _tokenStorage.clearTokens();
  // Navigate to login screen
  return false;
}
```

---

### Issue 3: Tokens persist after logout

**Cause**: Tokens not cleared from secure storage

**Solution**:
```dart
// Ensure logout clears ALL tokens
Future<void> logout() async {
  await _tokenStorage.clearTokens();
  
  // Also clear any cached user data
  _currentUser = null;
  
  notifyListeners(); // If using state management
}
```

---

### Issue 4: "Password is too long" error during registration

**Cause**: Bcrypt has 72-byte limit

**Solution**:
```dart
// Validate password length (bytes, not characters)
if (password.length > 72) {
  return 'Password is too long (max 72 characters)';
}
```

---

### Issue 5: App doesn't auto-refresh token

**Cause**: Interceptor not configured properly

**Solution**:
```dart
// Ensure Dio interceptor is set up BEFORE making any requests
final apiClient = ApiClient(
  baseUrl: baseUrl,
  authService: authService,
);
// Interceptor is set up in constructor

// For http package, implement manual retry logic in every call
```

---

## 📚 Additional Resources

### API Endpoints Reference

| Endpoint | Method | Auth Required | Description |
|----------|--------|---------------|-------------|
| `/auth/register` | POST | No | Register new student |
| `/auth/register/admin` | POST | Active admin | Register admin |
| `/auth/login` | POST | No | Login & get tokens |
| `/auth/refresh` | POST | No | Refresh access token |
| `/auth/me` | GET | Yes | Get user profile |
| `/activities` | GET | Yes | List activities |
| `/activities/{id}/register` | POST | Yes | Register for activity |
| `/me/registrations` | GET | Yes | Get my registrations |

### Token Format

**Access Token** (JWT):
```
eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiJ1c2VyLWlkIiwiZXhwIjoxNzAyOTE1MjAwLCJ0eXBlIjoiYWNjZXNzIn0.signature
```

**Decoded**:
```json
{
  "sub": "user-id",
  "exp": 1702915200,
  "type": "access"
}
```

---

## 🎓 Best Practices Summary

1. **Security**
   - ✅ Use `flutter_secure_storage` for tokens
   - ✅ Never log tokens
   - ✅ Clear tokens on logout
   - ✅ Use HTTPS in production

2. **User Experience**
   - ✅ Implement automatic token refresh
   - ✅ Show loading indicators
   - ✅ Handle network errors gracefully
   - ✅ Keep users logged in across app restarts

3. **Error Handling**
   - ✅ Handle 401 (unauthorized)
   - ✅ Handle 403 (forbidden)
   - ✅ Handle network errors
   - ✅ Show user-friendly messages

4. **Testing**
   - ✅ Unit test auth service
   - ✅ Test token refresh flow
   - ✅ Test error scenarios
   - ✅ Test logout clears tokens

---

## 🚀 Migration Checklist

- [ ] Add required packages to `pubspec.yaml`
- [ ] Create `TokenStorage` service
- [ ] Create `AuthService` with login/refresh/logout
- [ ] Create `ApiClient` with interceptors
- [ ] Update login screen to use JWT
- [ ] Update all API calls to use `ApiClient`
- [ ] Implement automatic token refresh
- [ ] Implement logout functionality
- [ ] Test complete authentication flow
- [ ] Test token refresh mechanism
- [ ] Test error handling
- [ ] Remove old Basic Auth code

---

## 📞 Support

If you encounter issues during migration:

1. **Backend Issues**: Check [JWT_MIGRATION_GUIDE.md](JWT_MIGRATION_GUIDE.md)
2. **API Endpoint Changes**: Refer to backend API documentation
3. **Token Format**: Use JWT decoder to inspect tokens
4. **Network Errors**: Check backend server logs

---

**Migration Guide Version**: 1.0  
**Last Updated**: December 15, 2025  
**Backend API Version**: Compatible with JWT auth implementation

---

Happy coding! 🎉
