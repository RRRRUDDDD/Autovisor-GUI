import { useCallback, useRef, useState } from 'react';
import {
  getUnboundSchoolHint,
  validateLoginPassword,
  validatePhoneAccount,
  validateSchoolName,
  validateStudentId,
} from './loginValidation';

const EMPTY_FIELD_ERRORS = {
  username: '',
  phonePassword: '',
  school: '',
  studentId: '',
  studentPassword: '',
};

/**
 * Derive initial login form values from persisted saved credentials, runtime session, and config.
 */
function deriveInitialLoginState(runtime, config) {
  const savedLogin = runtime?.savedLogin || null;
  const savedMode =
    savedLogin?.loginMode || runtime?.session?.loginMode || config?.loginMode || '';
  const initialMode =
    savedMode === 'student'
      ? 'student'
      : savedMode === 'qrcode'
        ? 'qrcode'
        : 'phone';

  const hasSavedPhone = Boolean(
    savedLogin?.rememberPhone &&
      (savedLogin?.phoneUsername ||
        savedLogin?.phonePassword ||
        savedLogin?.hasSavedPhonePassword)
  );
  const hasSavedStudent = Boolean(
    savedLogin?.rememberStudent &&
      (savedLogin?.schoolName ||
        savedLogin?.studentId ||
        savedLogin?.studentPassword ||
        savedLogin?.hasSavedStudentPassword)
  );
  const fallbackConfigPhone = Boolean(
    !savedLogin && config?.loginMode !== 'student' && config?.username && config?.password
  );
  const fallbackConfigStudent = Boolean(
    !savedLogin &&
      config?.loginMode === 'student' &&
      (config?.schoolName || config?.studentId) &&
      config?.password
  );

  let selectedSchool = null;
  if (hasSavedStudent && savedLogin.schoolName) {
    selectedSchool = { schoolId: savedLogin.schoolId || '', name: savedLogin.schoolName };
  } else if (fallbackConfigStudent && config?.schoolName) {
    selectedSchool = { schoolId: config?.schoolId || '', name: config.schoolName };
  } else if (runtime?.session?.schoolName) {
    selectedSchool = { schoolId: runtime.session.schoolId || '', name: runtime.session.schoolName };
  }

  return {
    initialMode,
    username: hasSavedPhone
      ? savedLogin.phoneUsername || ''
      : config?.loginMode !== 'student'
        ? config?.username || ''
        : '',
    phonePassword: hasSavedPhone
      ? savedLogin.phonePassword || ''
      : fallbackConfigPhone
        ? config?.password || ''
        : '',
    schoolQuery: hasSavedStudent
      ? savedLogin.schoolName || ''
      : fallbackConfigStudent
        ? config?.schoolName || ''
        : runtime?.session?.schoolName || '',
    selectedSchool,
    studentId: hasSavedStudent
      ? savedLogin.studentId || ''
      : fallbackConfigStudent
        ? config?.studentId || ''
        : runtime?.session?.loginMode === 'student'
          ? runtime?.session?.account || ''
          : '',
    studentPassword: hasSavedStudent
      ? savedLogin.studentPassword || ''
      : fallbackConfigStudent
        ? config?.password || ''
        : '',
    rememberCredentials: hasSavedPhone || fallbackConfigPhone,
    rememberStudentCredentials: hasSavedStudent || fallbackConfigStudent,
    hasEncryptedPhonePassword: Boolean(
      savedLogin?.rememberPhone && savedLogin?.hasSavedPhonePassword && !savedLogin?.phonePassword
    ),
    hasEncryptedStudentPassword: Boolean(
      savedLogin?.rememberStudent &&
        savedLogin?.hasSavedStudentPassword &&
        !savedLogin?.studentPassword
    ),
  };
}

export function useLoginFormState({ runtime, config, error, clearError }) {
  const initialRef = useRef(null);
  if (!initialRef.current) {
    initialRef.current = deriveInitialLoginState(runtime, config);
  }
  const initial = initialRef.current;

  const savedLogin = runtime?.savedLogin || null;
  const hasSavedPhone = Boolean(
    savedLogin?.rememberPhone &&
      (savedLogin?.phoneUsername ||
        savedLogin?.phonePassword ||
        savedLogin?.hasSavedPhonePassword)
  );
  const hasSavedStudent = Boolean(
    savedLogin?.rememberStudent &&
      (savedLogin?.schoolName ||
        savedLogin?.studentId ||
        savedLogin?.studentPassword ||
        savedLogin?.hasSavedStudentPassword)
  );

  const [username, setUsername] = useState(initial.username);
  const [phonePassword, setPhonePassword] = useState(initial.phonePassword);
  const [schoolQuery, setSchoolQuery] = useState(initial.schoolQuery);
  const [selectedSchool, setSelectedSchool] = useState(initial.selectedSchool);
  const [studentId, setStudentId] = useState(initial.studentId);
  const [studentPassword, setStudentPassword] = useState(initial.studentPassword);
  const [showPassword, setShowPassword] = useState(false);
  const [rememberCredentials, setRememberCredentials] = useState(initial.rememberCredentials);
  const [rememberStudentCredentials, setRememberStudentCredentials] = useState(
    initial.rememberStudentCredentials
  );
  const [hasEncryptedPhonePassword, setHasEncryptedPhonePassword] = useState(
    initial.hasEncryptedPhonePassword
  );
  const [hasEncryptedStudentPassword, setHasEncryptedStudentPassword] = useState(
    initial.hasEncryptedStudentPassword
  );
  const [fieldErrors, setFieldErrors] = useState(EMPTY_FIELD_ERRORS);
  const [dirtyFields, setDirtyFields] = useState({});
  const [schoolBlurred, setSchoolBlurred] = useState(false);

  const usernameInputRef = useRef(null);
  const phonePasswordInputRef = useRef(null);
  const schoolInputRef = useRef(null);
  const studentIdInputRef = useRef(null);
  const studentPasswordInputRef = useRef(null);

  const resetValidation = useCallback(() => {
    setFieldErrors(EMPTY_FIELD_ERRORS);
    setSchoolBlurred(false);
  }, []);

  const clearPasswordForMode = useCallback((targetMode) => {
    if (targetMode === 'phone') setPhonePassword('');
    else if (targetMode === 'student') setStudentPassword('');
  }, []);

  const clearModeFields = useCallback((targetMode) => {
    if (targetMode === 'phone') {
      setUsername('');
      setPhonePassword('');
      setHasEncryptedPhonePassword(false);
      setRememberCredentials(false);
      setFieldErrors((prev) => ({ ...prev, username: '', phonePassword: '' }));
      setDirtyFields((prev) => ({ ...prev, username: false, phonePassword: false }));
    } else if (targetMode === 'student') {
      setSchoolQuery('');
      setSelectedSchool(null);
      setStudentId('');
      setStudentPassword('');
      setHasEncryptedStudentPassword(false);
      setRememberStudentCredentials(false);
      setSchoolBlurred(false);
      setFieldErrors((prev) => ({ ...prev, school: '', studentId: '', studentPassword: '' }));
      setDirtyFields((prev) => ({
        ...prev,
        school: false,
        studentId: false,
        studentPassword: false,
      }));
    }
  }, []);

  const validateAndBuildCredentials = useCallback(
    (mode) => {
      const usingSavedPhonePw = mode === 'phone' && !phonePassword && hasEncryptedPhonePassword;
      const usingSavedStudentPw =
        mode === 'student' && !studentPassword && hasEncryptedStudentPassword;

      if (mode === 'phone') {
        const nextUsernameErr = validatePhoneAccount(username);
        const nextPasswordErr = validateLoginPassword(phonePassword, {
          useSavedPassword: usingSavedPhonePw,
          mode: 'phone',
        });
        if (nextUsernameErr || nextPasswordErr) {
          setFieldErrors((prev) => ({
            ...prev,
            username: nextUsernameErr,
            phonePassword: nextPasswordErr,
          }));
          clearError();
          if (nextUsernameErr) usernameInputRef.current?.focus();
          else phonePasswordInputRef.current?.focus();
          return null;
        }
      } else if (mode === 'student') {
        const nextSchoolErr = validateSchoolName({ schoolQuery, selectedSchool });
        const nextStudentIdErr = validateStudentId(studentId);
        const nextPasswordErr = validateLoginPassword(studentPassword, {
          useSavedPassword: usingSavedStudentPw,
          mode: 'student',
        });
        if (nextSchoolErr || nextStudentIdErr || nextPasswordErr) {
          setFieldErrors((prev) => ({
            ...prev,
            school: nextSchoolErr,
            studentId: nextStudentIdErr,
            studentPassword: nextPasswordErr,
          }));
          clearError();
          if (nextSchoolErr) schoolInputRef.current?.focus();
          else if (nextStudentIdErr) studentIdInputRef.current?.focus();
          else studentPasswordInputRef.current?.focus();
          return null;
        }
      }

      setFieldErrors(EMPTY_FIELD_ERRORS);
      return {
        username: mode === 'phone' ? username.trim() : '',
        schoolId: mode === 'student' ? selectedSchool?.schoolId || '' : '',
        schoolName: mode === 'student' ? (selectedSchool?.name || schoolQuery).trim() : '',
        studentId: mode === 'student' ? studentId.trim() : '',
        password: mode === 'phone' ? phonePassword : mode === 'student' ? studentPassword : '',
        useSavedPassword: usingSavedPhonePw || usingSavedStudentPw,
        rememberCredentials:
          mode === 'phone'
            ? rememberCredentials
            : mode === 'student'
              ? rememberStudentCredentials
              : false,
      };
    },
    [
      phonePassword,
      hasEncryptedPhonePassword,
      studentPassword,
      hasEncryptedStudentPassword,
      username,
      schoolQuery,
      selectedSchool,
      studentId,
      rememberCredentials,
      rememberStudentCredentials,
      clearError,
    ]
  );

  const toggleShowPassword = useCallback(() => setShowPassword((s) => !s), []);

  const handleChangeUsername = (val) => {
    setUsername(val);
    setDirtyFields((prev) => ({ ...prev, username: true }));
    if (error) clearError();
    if (fieldErrors.username) {
      setFieldErrors((prev) => ({ ...prev, username: validatePhoneAccount(val) }));
    }
  };

  const handleBlurUsername = () => {
    if (dirtyFields.username || username.trim()) {
      setFieldErrors((prev) => ({ ...prev, username: validatePhoneAccount(username) }));
    }
  };

  const handleChangePhonePassword = (val) => {
    setPhonePassword(val);
    setDirtyFields((prev) => ({ ...prev, phonePassword: true }));
    if (val) setHasEncryptedPhonePassword(false);
    if (error) clearError();
    if (fieldErrors.phonePassword) {
      setFieldErrors((prev) => ({
        ...prev,
        phonePassword: validateLoginPassword(val, {
          useSavedPassword: !val && hasEncryptedPhonePassword,
          mode: 'phone',
        }),
      }));
    }
  };

  const handleBlurPhonePassword = () => {
    if (dirtyFields.phonePassword) {
      setFieldErrors((prev) => ({
        ...prev,
        phonePassword: validateLoginPassword(phonePassword, {
          useSavedPassword: !phonePassword && hasEncryptedPhonePassword,
          mode: 'phone',
        }),
      }));
    }
  };

  const handleChangeSchoolQuery = (val) => {
    setSchoolQuery(val);
    setDirtyFields((prev) => ({ ...prev, school: true }));
    if (error) clearError();
    if (fieldErrors.school) {
      setFieldErrors((prev) => ({
        ...prev,
        school: validateSchoolName({ schoolQuery: val, selectedSchool: null }),
      }));
    }
  };

  const handleBlurSchool = () => {
    setSchoolBlurred(true);
    if (dirtyFields.school) {
      setFieldErrors((prev) => ({
        ...prev,
        school: validateSchoolName({ schoolQuery, selectedSchool }),
      }));
    }
  };

  const handleSelectSchool = (item) => {
    setSelectedSchool(item);
    if (item?.name) {
      setFieldErrors((prev) => ({ ...prev, school: '' }));
    }
  };

  const handleChangeStudentId = (val) => {
    setStudentId(val);
    setDirtyFields((prev) => ({ ...prev, studentId: true }));
    if (error) clearError();
    if (fieldErrors.studentId) {
      setFieldErrors((prev) => ({ ...prev, studentId: validateStudentId(val) }));
    }
  };

  const handleBlurStudentId = () => {
    if (dirtyFields.studentId || studentId.trim()) {
      setFieldErrors((prev) => ({ ...prev, studentId: validateStudentId(studentId) }));
    }
  };

  const handleChangeStudentPassword = (val) => {
    setStudentPassword(val);
    setDirtyFields((prev) => ({ ...prev, studentPassword: true }));
    if (val) setHasEncryptedStudentPassword(false);
    if (error) clearError();
    if (fieldErrors.studentPassword) {
      setFieldErrors((prev) => ({
        ...prev,
        studentPassword: validateLoginPassword(val, {
          useSavedPassword: !val && hasEncryptedStudentPassword,
          mode: 'student',
        }),
      }));
    }
  };

  const handleBlurStudentPassword = () => {
    if (dirtyFields.studentPassword) {
      setFieldErrors((prev) => ({
        ...prev,
        studentPassword: validateLoginPassword(studentPassword, {
          useSavedPassword: !studentPassword && hasEncryptedStudentPassword,
          mode: 'student',
        }),
      }));
    }
  };

  const schoolHint = schoolBlurred
    ? getUnboundSchoolHint({ schoolQuery, selectedSchool })
    : '';

  return {
    initialMode: initial.initialMode,
    resetValidation,
    clearPasswordForMode,
    clearModeFields,
    validateAndBuildCredentials,
    phoneFormBaseProps: {
      username,
      onChangeUsername: handleChangeUsername,
      onBlurUsername: handleBlurUsername,
      password: phonePassword,
      onChangePassword: handleChangePhonePassword,
      onBlurPassword: handleBlurPhonePassword,
      showPassword,
      onToggleShowPassword: toggleShowPassword,
      rememberCredentials,
      onChangeRemember: setRememberCredentials,
      hasSavedPhone: hasSavedPhone || hasEncryptedPhonePassword,
      fieldErrors: {
        username: fieldErrors.username,
        password: fieldErrors.phonePassword,
      },
      usernameInputRef,
      passwordInputRef: phonePasswordInputRef,
      passwordPlaceholder: hasEncryptedPhonePassword
        ? '已加密保存密码，留空可直接登录'
        : '请输入密码',
    },
    studentFormBaseProps: {
      schoolQuery,
      onChangeSchoolQuery: handleChangeSchoolQuery,
      onBlurSchool: handleBlurSchool,
      selectedSchool,
      onSelectSchool: handleSelectSchool,
      studentId,
      onChangeStudentId: handleChangeStudentId,
      onBlurStudentId: handleBlurStudentId,
      password: studentPassword,
      onChangePassword: handleChangeStudentPassword,
      onBlurPassword: handleBlurStudentPassword,
      showPassword,
      onToggleShowPassword: toggleShowPassword,
      rememberCredentials: rememberStudentCredentials,
      onChangeRemember: setRememberStudentCredentials,
      hasSavedStudent: hasSavedStudent || hasEncryptedStudentPassword,
      fieldErrors: {
        school: fieldErrors.school,
        studentId: fieldErrors.studentId,
        password: fieldErrors.studentPassword,
      },
      schoolHint,
      schoolInputRef,
      studentIdInputRef,
      passwordInputRef: studentPasswordInputRef,
      passwordPlaceholder: hasEncryptedStudentPassword
        ? '已加密保存密码，留空可直接登录'
        : '请输入密码',
    },
  };
}
