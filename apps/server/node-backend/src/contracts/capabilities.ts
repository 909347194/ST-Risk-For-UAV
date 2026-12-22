/** Physical sensor ratings. Absent fields mean unavailable or not requested. */
export interface SensorRatings {
  rgb_mp?: number;
  thermal_width_px?: number;
  lidar_points_per_s?: number;
  multispectral_bands?: number;
  rtk?: boolean;
}
