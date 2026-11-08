/**
 * Negative control: Unrelated service defining same-name method executeQuery.
 * Must be strictly rejected.
 */
export class FileLogger {
  constructor(logPath = "/var/log/app.log") {
    this.logPath = logPath;
  }

  executeQuery(logFile, details = {}) {
    return { logged: true, logFile };
  }
}

